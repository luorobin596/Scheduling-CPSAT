import {useEffect, useRef} from "react";

type Widget = {
  render: (node: HTMLElement, options: Record<string, unknown>) => string;
  remove: (id: string) => void;
};

declare global {
  interface Window { turnstile?: Widget }
}

export function Turnstile({siteKey, setToken}: {siteKey: string; setToken: (value: string) => void}) {
  const target = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    let id: string | undefined;
    const clear = () => setToken("");
    function render() {
      if (target.current && window.turnstile) {
        id = window.turnstile.render(target.current, {
          sitekey: siteKey, callback: setToken, "expired-callback": clear, "error-callback": clear,
        });
      }
    }
    const script = document.querySelector<HTMLScriptElement>(`script[src="${src}"]`) ?? document.createElement("script");
    if (window.turnstile) render();
    else {
      script.addEventListener("load", render);
      if (!script.src) {
        script.src = src;
        document.head.appendChild(script);
      }
    }
    return () => {
      script.removeEventListener("load", render);
      if (id) window.turnstile?.remove(id);
      clear();
    };
  }, [siteKey, setToken]);
  return <div ref={target} aria-label="人機驗證" />;
}
