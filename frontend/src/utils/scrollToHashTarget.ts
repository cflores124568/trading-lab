import { useLocation } from "@solidjs/router";
import { createEffect } from "solid-js";

// The router scrolls to a hash on navigation, before resource-backed content
// renders. Pages whose anchor sits behind loaded data call this so a deep link
// still lands on the section once it exists. It scrolls once per mount.
export function scrollToHashTarget(id: string, ready: () => boolean): void {
  const location = useLocation();
  let scrolled = false;

  createEffect(() => {
    if (scrolled || location.hash !== `#${id}` || !ready()) {
      return;
    }

    scrolled = true;
    requestAnimationFrame(() => {
      document.getElementById(id)?.scrollIntoView({ block: "start" });
    });
  });
}
