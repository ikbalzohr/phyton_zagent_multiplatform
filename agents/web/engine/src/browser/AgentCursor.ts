import type { Page } from "playwright-core";

export const AGENT_CURSOR_ELEMENT_ID = "zagent-agent-cursor";

/**
 * Injected into every page the engine controls. Draws a visible agent cursor
 * (an orange arrow) that follows the real mouse position and shows a ring
 * while the agent holds a click, so the user can see where the agent is
 * pointing -- the same idea as the Muse extension's mouse.
 * pointer-events:none so it never intercepts clicks, and it is hidden
 * automatically while a screenshot is captured (see setAgentCursorVisible)
 * so screenshots stay clean.
 *
 * Takeover-only: the cursor is injected but starts HIDDEN. It is shown only
 * while Zagent is actively driving the browser (see withAgentCursor) and
 * hidden again shortly after the action finishes, so it never sits on the
 * screen while the user is browsing normally.
 */
export const AGENT_CURSOR_INIT_SCRIPT = `(() => {
  if (document.getElementById("${AGENT_CURSOR_ELEMENT_ID}")) return;
  const el = document.createElement("div");
  el.id = "${AGENT_CURSOR_ELEMENT_ID}";
  el.setAttribute("aria-hidden", "true");
  el.style.cssText = "position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;display:none;transform:translate(-100px,-100px);transition:transform 60ms linear;will-change:transform;";
  el.innerHTML = '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg"><path d="M4 2 L4 20 L9 15.5 L12 22 L14.5 20.8 L11.5 14.2 L18 14 Z" fill="#f97316" stroke="#ffffff" stroke-width="1.5" stroke-linejoin="round"/></svg><span style="display:none;position:absolute;left:18px;top:18px;width:26px;height:26px;border:2px solid #f97316;border-radius:50%;box-sizing:border-box;"></span>';
  const ring = el.querySelector("span");
  const move = (x, y) => { el.style.transform = "translate(" + x + "px," + y + "px)"; };
  window.addEventListener("mousemove", (e) => move(e.clientX, e.clientY), { passive: true });
  window.addEventListener("mousedown", () => { if (ring) ring.style.display = "block"; }, { passive: true });
  window.addEventListener("mouseup", () => { if (ring) ring.style.display = "none"; }, { passive: true });
  (document.body || document.documentElement).appendChild(el);
  window.__zagentSetCursorVisible = (visible) => { el.style.display = visible ? "" : "none"; };
})();`;

export function isAgentCursorEnabled(settings: { showAgentCursor?: boolean }): boolean {
  return settings.showAgentCursor !== false;
}

export async function installAgentCursor(page: Page, enabled: boolean): Promise<void> {
  if (!enabled) return;
  try {
    await page.addInitScript(AGENT_CURSOR_INIT_SCRIPT);
  } catch {
    // Ignore: the page may already be closed or not support init scripts.
  }
  try {
    await page.evaluate(AGENT_CURSOR_INIT_SCRIPT);
  } catch {
    // Ignore: the page may already be closed or still loading.
  }
}

export async function setAgentCursorVisible(page: Page, visible: boolean): Promise<void> {
  try {
    await page.evaluate(
      ({ visible: v, id }: { visible: boolean; id: string }) => {
        const fn = (window as unknown as { __zagentSetCursorVisible?: (visible: boolean) => void }).__zagentSetCursorVisible;
        if (typeof fn === "function") fn(v);
        else {
          const el = document.getElementById(id);
          if (el) el.style.display = v ? "" : "none";
        }
      },
      { visible, id: AGENT_CURSOR_ELEMENT_ID },
    );
  } catch {
    // Ignore: the page may already be closed.
  }
}

/**
 * Show the agent cursor while Zagent drives the browser, then hide it again
 * shortly after the action finishes. When the cursor feature is disabled
 * the action just runs with no cursor. The hide is delayed so the user can
 * see where the agent pointed before the cursor disappears until the next
 * takeover.
 */
export async function withAgentCursor<T>(
  page: Page,
  enabled: boolean,
  action: () => Promise<T>,
  hideDelayMs = 1000,
): Promise<T> {
  if (!enabled) return action();
  await setAgentCursorVisible(page, true);
  try {
    return await action();
  } finally {
    const p = page;
    setTimeout(() => {
      if (!p.isClosed()) setAgentCursorVisible(p, false).catch(() => undefined);
    }, hideDelayMs);
  }
}
