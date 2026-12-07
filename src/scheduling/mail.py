"""Pure versioned report email composition and controlled SMTP transport (D-API-01 / D-API-09 / D-API-11).

Strictly free of OR-Tools, SQLite, and FastAPI imports.
Distinguishes pre-DATA definite SMTP rejections (FAILED) from mid/post-DATA ambiguous
disconnects/timeouts (UNKNOWN), and never leaks SMTP passwords into repr, logs, or errors.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from email.message import EmailMessage
import logging
import os
import re
import smtplib
import ssl
from typing import Any, Literal, Protocol

from jinja2 import Environment, StrictUndefined

from .reporting import _parse_safe_hex

logger = logging.getLogger(__name__)

SmtpSecurity = Literal["STARTTLS", "SSL", "NONE"]
_VALID_SECURITY = frozenset({"STARTTLS", "SSL", "NONE"})
_MAX_RECIPIENT_LENGTH = 320
_UNICODE_LINE_BREAKS = frozenset({"\x85", "\u2028", "\u2029"})
_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)


class MailError(RuntimeError):
    """Base error for mail composition or SMTP delivery."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class MailNotConfiguredError(MailError):
    """Raised when SMTP settings are not configured."""

    def __init__(self, message: str = "尚未設定 SMTP 郵件伺服器，請先設定環境變數後再寄送") -> None:
        super().__init__("MAIL_NOT_CONFIGURED", message)


class MailDeliveryDefiniteFailure(MailError):
    """Raised when SMTP delivery definitely failed BEFORE message DATA acceptance."""


class MailDeliveryAmbiguousError(MailError):
    """Raised when connection/response dropped during or after DATA so acceptance cannot be confirmed."""


def validate_email_recipient(recipient: str) -> str:
    """Validate and normalize a single email address, blocking header-injection and multi-recipient strings."""
    if not isinstance(recipient, str):
        raise ValueError("收件人信箱必須為字串")
    if any(
        ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in _UNICODE_LINE_BREAKS
        for ch in recipient
    ):
        raise ValueError("收件人信箱不可包含控制字元或換行字元")
    cleaned = recipient.strip()
    if not cleaned:
        raise ValueError("請輸入收件人信箱")
    if len(cleaned) > _MAX_RECIPIENT_LENGTH:
        raise ValueError(f"收件人信箱長度不可超過 {_MAX_RECIPIENT_LENGTH} 字元")
    if ".." in cleaned or not _EMAIL_RE.match(cleaned):
        raise ValueError("收件人信箱格式不正確，請輸入單一有效電子郵件地址")
    local_part = cleaned.split("@", 1)[0]
    if local_part.startswith(".") or local_part.endswith("."):
        raise ValueError("收件人信箱格式不正確，請輸入單一有效電子郵件地址")
    return cleaned


def _redact(text: str, secret: str | None) -> str:
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    from_address: str
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    security: SmtpSecurity = "STARTTLS"
    timeout_seconds: float = 15.0

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError("SMTP_HOST must be non-empty")
        if not isinstance(self.port, int) or isinstance(self.port, bool) or not (1 <= self.port <= 65535):
            raise ValueError("SMTP_PORT must be an integer between 1 and 65535")
        if self.security not in _VALID_SECURITY:
            raise ValueError(f"SMTP_SECURITY must be one of {sorted(_VALID_SECURITY)}")
        cleaned_from = validate_email_recipient(self.from_address)
        if cleaned_from != self.from_address:
            raise ValueError("SMTP_FROM must not have leading or trailing whitespace")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SmtpSettings | None:
        source = os.environ if env is None else env
        host = (source.get("SMTP_HOST") or "").strip()
        from_addr = (source.get("SMTP_FROM") or "").strip()
        if not host or not from_addr:
            return None
        sec_raw = (source.get("SMTP_SECURITY") or "STARTTLS").strip().upper()
        if sec_raw not in _VALID_SECURITY:
            raise ValueError(f"Unsupported SMTP_SECURITY: {sec_raw!r}")
        security: SmtpSecurity = sec_raw  # type: ignore[assignment]
        default_port = 465 if security == "SSL" else (587 if security == "STARTTLS" else 25)
        port_raw = (source.get("SMTP_PORT") or "").strip()
        if port_raw:
            try:
                port = int(port_raw)
            except ValueError as exc:
                raise ValueError(f"Invalid SMTP_PORT: {port_raw!r}") from exc
        else:
            port = default_port
        username = (source.get("SMTP_USER") or "").strip() or None
        password = source.get("SMTP_PASSWORD")
        if password == "":
            password = None
        return cls(
            host=host,
            port=port,
            from_address=from_addr,
            username=username,
            password=password,
            security=security,
        )


class MailSenderProtocol(Protocol):
    @property
    def is_configured(self) -> bool: ...

    @property
    def from_address(self) -> str | None: ...

    def send(self, message: EmailMessage) -> None: ...


class SmtpMailSender:
    """Real stdlib smtplib transport separating pre-DATA definite failures from DATA-phase ambiguity."""

    def __init__(self, settings: SmtpSettings) -> None:
        self.settings = settings

    @property
    def is_configured(self) -> bool:
        return True

    @property
    def from_address(self) -> str:
        return self.settings.from_address

    def send(self, message: EmailMessage) -> None:
        s = self.settings
        recipient = validate_email_recipient(str(message["To"] or ""))
        raw_bytes = message.as_bytes()
        server: smtplib.SMTP | None = None
        entered_data = False

        try:
            if s.security == "SSL":
                context = ssl.create_default_context()
                server = smtplib.SMTP_SSL(s.host, s.port, timeout=s.timeout_seconds, context=context)
            else:
                server = smtplib.SMTP(s.host, s.port, timeout=s.timeout_seconds)
            server.ehlo()
            if s.security == "STARTTLS":
                context = ssl.create_default_context()
                server.starttls(context=context)
                server.ehlo()
            if s.username:
                server.login(s.username, s.password or "")

            code, resp = server.mail(s.from_address)
            if not (200 <= code < 300):
                raise MailDeliveryDefiniteFailure(
                    "SMTP_MAIL_FROM_REJECTED",
                    f"SMTP 拒絕寄件人（{code}）：{_redact(resp.decode('utf-8', 'replace'), s.password)}",
                )

            code, resp = server.rcpt(recipient)
            if not (200 <= code < 300):
                raise MailDeliveryDefiniteFailure(
                    "SMTP_RECIPIENT_REJECTED",
                    f"SMTP 拒絕收件人（{code}）：{_redact(resp.decode('utf-8', 'replace'), s.password)}",
                )

            entered_data = True
            code, resp = server.data(raw_bytes)
            if not (200 <= code < 300):
                raise MailDeliveryDefiniteFailure(
                    "SMTP_DATA_REJECTED",
                    f"SMTP 拒絕郵件內容（{code}）：{_redact(resp.decode('utf-8', 'replace'), s.password)}",
                )
        except MailError:
            raise
        except smtplib.SMTPAuthenticationError as exc:
            raise MailDeliveryDefiniteFailure(
                "SMTP_AUTH_FAILED",
                f"SMTP 驗證失敗（{exc.smtp_code}）",
            ) from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise MailDeliveryDefiniteFailure(
                "SMTP_RECIPIENT_REJECTED",
                "SMTP 拒絕收件人信箱",
            ) from exc
        except smtplib.SMTPSenderRefused as exc:
            raise MailDeliveryDefiniteFailure(
                "SMTP_MAIL_FROM_REJECTED",
                f"SMTP 拒絕寄件人信箱（{exc.smtp_code}）",
            ) from exc
        except smtplib.SMTPDataError as exc:
            raise MailDeliveryDefiniteFailure(
                "SMTP_DATA_REJECTED",
                f"SMTP 拒絕郵件內容（{exc.smtp_code}）",
            ) from exc
        except (smtplib.SMTPServerDisconnected, TimeoutError, OSError, smtplib.SMTPException) as exc:
            msg = _redact(str(exc), s.password)
            if entered_data:
                raise MailDeliveryAmbiguousError(
                    "SMTP_DATA_RESPONSE_UNKNOWN",
                    f"郵件送出回應中斷，無法確認 SMTP 是否已接受：{msg}",
                ) from exc
            raise MailDeliveryDefiniteFailure(
                "SMTP_CONNECT_FAILED",
                f"無法連線或交握 SMTP 伺服器：{msg}",
            ) from exc
        except Exception as exc:
            # Never leak credentials (e.g. UnicodeEncodeError from smtplib.login on non-ASCII password).
            msg = _redact(str(exc), s.password)
            if entered_data:
                raise MailDeliveryAmbiguousError(
                    "SMTP_DATA_RESPONSE_UNKNOWN",
                    f"郵件送出期間發生未預期異常（{type(exc).__name__}），無法確認是否已接受",
                ) from exc
            raise MailDeliveryDefiniteFailure(
                "SMTP_PRE_DATA_ERROR",
                f"SMTP 寄送前置階段失敗（{type(exc).__name__}）：{msg}",
            ) from exc
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    try:
                        server.close()
                    except Exception:
                        pass


class EnvSmtpMailSender:
    """Environment-configured SMTP sender reading SMTP_* dynamically without persisting credentials."""

    def _settings(self) -> SmtpSettings | None:
        return SmtpSettings.from_env()

    @property
    def is_configured(self) -> bool:
        try:
            return self._settings() is not None
        except ValueError as exc:
            logger.warning("Invalid SMTP environment configuration: %s", exc)
            return False

    @property
    def from_address(self) -> str | None:
        try:
            cfg = self._settings()
            return cfg.from_address if cfg is not None else None
        except ValueError as exc:
            logger.warning("Invalid SMTP environment configuration: %s", exc)
            return None

    def send(self, message: EmailMessage) -> None:
        cfg = self._settings()
        if cfg is None:
            raise MailNotConfiguredError()
        SmtpMailSender(cfg).send(message)


_EMAIL_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8">
  <title>{{ identity.month }} 月診所排班報告（{{ identity.runId[:8] }}）</title>
</head>
<body style="margin:0;padding:16px;font-family:'Noto Sans CJK TC','Noto Sans TC','PingFang TC','Microsoft JhengHei',sans-serif;font-size:13px;line-height:1.45;color:#111827;background:#ffffff;">
  <div style="border:1px solid #cbd5e1;border-radius:6px;padding:10px 14px;background:#f8fafc;margin-bottom:14px;">
    <h1 style="margin:0 0 6px;font-size:18px;color:#0f2942;">{{ identity.month }} 月診所排班報告</h1>
    <p style="margin:0;font-size:12px;color:#334155;">
      工作版本：<code>{{ identity.runId }}</code> ｜ 結果識別：<code>{{ identity.resultId }}</code> ｜ 設定版本：<code>{{ identity.configurationId }}</code> ｜ 報告範本：<code>{{ templateVersion }}</code><br>
      求解狀態：<strong>{{ identity.solverStatusLabel }}</strong>（已證明前綴 {{ identity.provenPrefix }} / {{ identity.totalObjectives }}）{% if identity.stopReason %} ｜ 停止原因：<code>{{ identity.stopReason }}</code>{% endif %}
    </p>
    <p style="margin:6px 0 0;font-size:12px;color:#1e3a5f;">
      本信件內文表格與隨附 PDF 皆取自同一凍結版本快照；正常工時／達成率／單節／週班型採正常快照口徑，回補／總工時／週六最終分配與剩餘缺額採最終出勤口徑。
    </p>
  </div>

  <h2 style="font-size:14px;color:#0f2942;border-bottom:2px solid #1e3a5f;padding-bottom:3px;margin:14px 0 6px;">一、{{ identity.month }} 月班表（唯讀）</h2>
  <table cellpadding="4" cellspacing="0" style="width:100%;border-collapse:collapse;margin-bottom:14px;font-size:12px;">
    <thead>
      <tr>
        <th colspan="2" style="border:1px solid #cbd5e1;background:#dbeafe;color:#0f2942;">{{ identity.month }}</th>
        {% if scheduleTable.ftStaff %}
        <th colspan="{{ scheduleTable.ftStaff | length }}" style="border:1px solid #cbd5e1;background:#dbeafe;color:#0f2942;">正職（FT）</th>
        {% endif %}
        {% if scheduleTable.ptStaff %}
        <th colspan="{{ scheduleTable.ptStaff | length }}" style="border:1px solid #cbd5e1;border-left:2px solid #1e3a5f;background:#dbeafe;color:#0f2942;">兼職（PT，唯讀）</th>
        {% endif %}
      </tr>
      <tr>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">日期</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">星期</th>
        {% for person in scheduleTable.ftStaff %}
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">{{ person.staffLabel }}</th>
        {% endfor %}
        {% for person in scheduleTable.ptStaff %}
        <th style="border:1px solid #cbd5e1;{% if loop.first %}border-left:2px solid #1e3a5f;{% endif %}background:#e8f1fd;color:#0f2942;">{{ person.staffLabel }}</th>
        {% endfor %}
      </tr>
    </thead>
    <tbody>
      {% for row in scheduleTable.rows %}
      {% set row_bg = legend.sourceTints.clinicClosure | safe_hex('#d9d9d9') if row.isClosed else ('#e5e7eb' if row.isSunday else '') %}
      <tr>
        <th style="border:1px solid #cbd5e1;{% if row_bg %}background:{{ row_bg }};{% endif %}text-align:center;">{{ row.shortDate }}</th>
        <td style="border:1px solid #cbd5e1;{% if row_bg %}background:{{ row_bg }};{% endif %}text-align:center;">{{ row.weekdayLabel }}</td>
        {% for cell in row.cells %}
        {% set is_first_pt = scheduleTable.ptStaff and loop.index0 == (scheduleTable.ftStaff | length) %}
        {% set cell_bg = cell.backgroundColor | safe_hex or row_bg or ('#f8fafc' if cell.sourceKind == 'pt-readonly' else '') %}
        <td style="border:1px solid #cbd5e1;{% if is_first_pt %}border-left:2px solid #1e3a5f;{% endif %}{% if cell_bg %}background:{{ cell_bg }};{% endif %}text-align:center;font-weight:700;color:#111827;white-space:nowrap;">
          {% for tok in cell.tokens %}{% set safe_fg = tok.color | safe_hex %}<span{% if safe_fg %} style="color:{{ safe_fg }};"{% endif %}>{{ tok.text }}</span>{% endfor %}
        </td>
        {% endfor %}
      </tr>
      {% endfor %}
    </tbody>
  </table>

  <h2 style="font-size:14px;color:#0f2942;border-bottom:2px solid #1e3a5f;padding-bottom:3px;margin:14px 0 6px;">二、個人工時、正常達成率與單節統計</h2>
  <table cellpadding="4" cellspacing="0" style="width:100%;border-collapse:collapse;margin-bottom:14px;font-size:12px;">
    <thead>
      <tr>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">正職員工</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">正常＋回補（小時）</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">最終總工時</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">個人容量</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">正常達成率</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">非自願單節</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">自願單節</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">最終週六節／配對</th>
      </tr>
    </thead>
    <tbody>
      {% for row in hoursSummary %}
      <tr>
        <th style="border:1px solid #cbd5e1;text-align:left;">{{ row.staffLabel }}</th>
        <td style="border:1px solid #cbd5e1;text-align:center;"><strong>{{ row.hoursBreakdown }}</strong></td>
        <td style="border:1px solid #cbd5e1;text-align:center;"><strong>{{ row.finalHours }}</strong></td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ row.capacityHours }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ row.attainment.displayText }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ row.normalInvoluntarySingles }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ row.normalVoluntarySingles }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ row.finalSaturdayShifts }} ／ {{ row.finalSaturdayPairs }}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>

  <h2 style="font-size:14px;color:#0f2942;border-bottom:2px solid #1e3a5f;padding-bottom:3px;margin:14px 0 6px;">{% if templateVersion == 'report-3' %}三、軟目標偏差明細（未達軟目標／超標，正常快照，共 {{ weeklyTargets.softTargetGaps | length }} 筆）{% else %}三、未達軟目標缺口明細（正常快照，共 {{ weeklyTargets.softTargetGaps | length }} 筆）{% endif %}</h2>
  {% if weeklyTargets.softTargetGaps %}
  <table cellpadding="4" cellspacing="0" style="width:100%;border-collapse:collapse;margin-bottom:14px;font-size:12px;">
    <thead>
      <tr>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">正職員工</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">週次</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">班型項目</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">調整後目標</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">實際達成</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">差額</th>
      </tr>
    </thead>
    <tbody>
      {% for gap in weeklyTargets.softTargetGaps %}
      {% set diff = gap.actual - gap.target %}
      <tr>
        <td style="border:1px solid #cbd5e1;text-align:left;">{{ gap.staffLabel }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">第 {{ gap.weekNumber }} 週</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ gap.metricLabel }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ gap.target }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ gap.actual }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;color:#9b1c1c;font-weight:700;">{% if diff > 0 %}+{{ diff }}{% else %}{{ diff }}{% endif %}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
  {% else %}
  <p style="margin:4px 0 12px;color:#164b41;">{% if templateVersion == 'report-3' %}所有正職員工於各完整週皆已精準達成調整後週班型軟目標，無缺口或超標。{% else %}所有正職員工於各完整週皆已達成調整後週班型軟目標，無缺口。{% endif %}</p>
  {% endif %}

  <h2 style="font-size:14px;color:#0f2942;border-bottom:2px solid #1e3a5f;padding-bottom:3px;margin:14px 0 6px;">四、待兼職補足剩餘名額（最終班口徑，共 {{ remainingShortfalls['items'] | length }} 筆）</h2>
  {% if remainingShortfalls['items'] %}
  <table cellpadding="4" cellspacing="0" style="width:100%;border-collapse:collapse;margin-bottom:14px;font-size:12px;">
    <thead>
      <tr>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">日期</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">星期</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">班別</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">職務／計數模式</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">目標人數</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">已排正職</th>
        <th style="border:1px solid #cbd5e1;background:#e8f1fd;color:#0f2942;">剩餘缺額</th>
      </tr>
    </thead>
    <tbody>
      {% for sf in remainingShortfalls['items'] %}
      <tr>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ sf.date }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ sf.weekdayLabel }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ sf.shiftLabel }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ sf.roleLabel }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ sf.targetCount }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;">{{ sf.assignedCount }}</td>
        <td style="border:1px solid #cbd5e1;text-align:center;color:#9b1c1c;font-weight:700;">{{ sf.shortfall }}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
  {% else %}
  <p style="margin:4px 0 12px;color:#164b41;">本月所有營業時段皆已滿足目標人數，無剩餘待兼職補足名額。</p>
  {% endif %}
</body>
</html>
"""


def _safe_hex_filter(value: Any, fallback: str = "") -> str:
    parsed = _parse_safe_hex(value)
    return parsed if parsed is not None else fallback


_EMAIL_JINJA_ENV = Environment(autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
_EMAIL_JINJA_ENV.filters["safe_hex"] = _safe_hex_filter
_EMAIL_TEMPLATE = _EMAIL_JINJA_ENV.from_string(_EMAIL_HTML_TEMPLATE)


def render_report_email_html(report_data: Mapping[str, Any]) -> str:
    return _EMAIL_TEMPLATE.render(**dict(report_data))


def render_report_email_text(report_data: Mapping[str, Any]) -> str:
    identity = report_data["identity"]
    lines = [
        f"{identity['month']} 月診所排班報告",
        f"工作版本：{identity['runId']}",
        f"結果識別：{identity['resultId']}",
        f"求解狀態：{identity['solverStatusLabel']}",
        "",
        "個人工時摘要（正常＋回補／總工時／正常達成率）：",
    ]
    for row in report_data.get("hoursSummary", ()):
        lines.append(
            f"- {row['staffLabel']}：{row['hoursBreakdown']} 小時（總 {row['finalHours']}h，達成率 {row['attainment']['displayText']}）"
        )
    shortfalls = (report_data.get("remainingShortfalls") or {}).get("items", ())
    lines.append("")
    lines.append(f"待兼職補足剩餘名額：共 {len(shortfalls)} 筆。完整表格與月班表請見本信 HTML 表格與隨附 PDF。")
    return "\n".join(lines)


def build_report_email(
    *,
    report_data: Mapping[str, Any],
    pdf_bytes: bytes,
    from_address: str,
    recipient: str,
    filename: str | None = None,
) -> EmailMessage:
    """Build multipart MIME email containing plain text, inline-styled HTML tables, and the frozen version PDF."""
    clean_from = validate_email_recipient(from_address)
    clean_to = validate_email_recipient(recipient)
    if not isinstance(pdf_bytes, (bytes, bytearray)) or not bytes(pdf_bytes).startswith(b"%PDF-"):
        raise ValueError("pdf_bytes must be a valid PDF payload")

    identity = report_data["identity"]
    safe_month = "".join(ch for ch in str(identity["month"]) if ch.isdigit() or ch == "-")
    safe_run = "".join(ch for ch in str(identity["runId"])[:8] if ch.isalnum())
    default_filename = f"schedule-{safe_month}-{safe_run}.pdf"
    if filename is not None:
        cleaned_name = "".join(ch for ch in str(filename) if 0x20 <= ord(ch) < 0x7F and ch not in '/\\";')
        att_filename = cleaned_name.strip() or default_filename
    else:
        att_filename = default_filename

    msg = EmailMessage()
    msg["From"] = clean_from
    msg["To"] = clean_to
    msg["Subject"] = f"[{safe_month}] 診所排班報告（版本 {safe_run}）"
    msg.set_content(render_report_email_text(report_data), subtype="plain", charset="utf-8")
    msg.add_alternative(render_report_email_html(report_data), subtype="html", charset="utf-8")
    msg.add_attachment(
        bytes(pdf_bytes),
        maintype="application",
        subtype="pdf",
        filename=att_filename,
    )
    return msg
