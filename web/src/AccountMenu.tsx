import {useEffect, useRef, useState} from "react";
import {useAuth} from "./auth";

type Props = {
  loggingOut: boolean;
  onLogout: () => Promise<void>;
  onDeleted: () => void;
};

export function AccountMenu({loggingOut, onLogout, onDeleted}: Props) {
  const {user, deleteAccount} = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");

  const wrapRef = useRef<HTMLDivElement>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const cancelBtnRef = useRef<HTMLButtonElement>(null);
  const triggerBtnRef = useRef<HTMLButtonElement>(null);
  const deletingRef = useRef(deleting);
  deletingRef.current = deleting;

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
        triggerBtnRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (dialogOpen) {
      if (!dialog.open) {
        dialog.showModal();
      }
      // Lock initial focus on 「取消」 only when dialog opens (not when deleting state toggles).
      cancelBtnRef.current?.focus();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [dialogOpen]);

  if (!user) return null;

  const displayLabel = user.name ? `${user.name}（${user.email}）` : user.email;

  function closeDialog() {
    if (deletingRef.current) return;
    setDialogOpen(false);
    setConfirmed(false);
    setDeleteError("");
    triggerBtnRef.current?.focus();
  }

  async function handleConfirmDelete() {
    if (!confirmed || deleting) return;
    setDeleting(true);
    setDeleteError("");
    const result = await deleteAccount();
    setDeleting(false);
    if (result.ok) {
      setDialogOpen(false);
      setMenuOpen(false);
      setConfirmed(false);
      onDeleted();
      return;
    }
    setDeleteError(result.message ?? "刪除帳號失敗，請稍後再試");
  }

  return (
    <div className="account-menu-wrap" ref={wrapRef}>
      <button
        ref={triggerBtnRef}
        type="button"
        className="header-auth-btn account-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? "account-menu-popover" : undefined}
        onClick={() => setMenuOpen(prev => !prev)}
      >
        <span className="auth-user-label" title={user.email}>
          {displayLabel}
        </span>
        <span aria-hidden="true">▾</span>
      </button>

      {menuOpen && (
        <div id="account-menu-popover" className="account-menu-popover" role="menu" aria-label="帳號選單">
          <div className="account-menu-header">
            {user.name && <strong>{user.name}</strong>}
            <span>{user.email}</span>
          </div>
          <button
            type="button"
            role="menuitem"
            className="account-menu-item"
            disabled={loggingOut}
            onClick={() => {
              setMenuOpen(false);
              void onLogout();
            }}
          >
            {loggingOut ? "登出中…" : "登出"}
          </button>
          <hr role="separator" className="account-menu-sep" />
          <button
            type="button"
            role="menuitem"
            className="account-menu-item account-menu-danger"
            onClick={() => {
              setMenuOpen(false);
              setConfirmed(false);
              setDeleteError("");
              setDialogOpen(true);
            }}
          >
            刪除帳號
          </button>
        </div>
      )}

      <dialog
        ref={dialogRef}
        className="delete-account-dialog"
        role="alertdialog"
        aria-labelledby="delete-account-title"
        aria-describedby="delete-account-desc"
        onCancel={event => {
          event.preventDefault();
          closeDialog();
        }}
        onClick={event => {
          if (event.target === dialogRef.current) {
            closeDialog();
          }
        }}
      >
        <div className="delete-account-dialog-inner">
          <h2 id="delete-account-title">永久刪除帳號與所有排班資料</h2>
          <div id="delete-account-desc">
            <p>
              確定後將永久刪除您的帳號紀錄（<code>{user.email}</code>）、診所設定參數、所有月份的排休資料，以及過去全部排班紀錄與班表，<strong>刪除後無法復原</strong>。
            </p>
            <p className="delete-account-note">
              此操作僅刪除本系統資料，不會刪除或影響您的 Google 帳號。
            </p>
          </div>
          <label className="delete-confirm-check">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={deleting}
              onChange={event => setConfirmed(event.target.checked)}
            />
            <span>我了解刪除後無法復原</span>
          </label>
          {deleteError && (
            <p role="alert" className="error-summary">
              {deleteError}
            </p>
          )}
          <div className="delete-dialog-actions">
            <button
              ref={cancelBtnRef}
              type="button"
              className="btn-secondary"
              disabled={deleting}
              onClick={closeDialog}
            >
              取消
            </button>
            <button
              type="button"
              className="btn-danger"
              disabled={!confirmed || deleting}
              onClick={() => void handleConfirmDelete()}
            >
              {deleting ? "刪除中…" : "確認永久刪除"}
            </button>
          </div>
        </div>
      </dialog>
    </div>
  );
}
