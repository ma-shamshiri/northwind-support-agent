import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/**
 * What every main screen must satisfy: no serious or critical accessibility violation,
 * no horizontal scrolling and, on a touch screen, controls a finger can hit (44 by 44).
 */
export async function checkScreen(page: Page, screen: string) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"])
    .analyze();
  const severe = violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id}: ${v.nodes[0]?.target.join(" ")}`);
  expect(severe, `axe on ${screen}`).toEqual([]);

  const layout = await page.evaluate(() => {
    const small: string[] = [];
    if (window.matchMedia("(pointer: coarse)").matches) {
      for (const el of document.querySelectorAll("a, button, input, textarea, summary")) {
        // A radio button is hit through its whole label.
        const box = (el.closest("label") ?? el).getBoundingClientRect();
        // Hidden controls have no size; half a pixel is the browser's rounding.
        if (box.width && box.height && (box.width < 43.5 || box.height < 43.5)) {
          const name = (el.textContent || el.getAttribute("type") || el.tagName).trim();
          small.push(`${name.slice(0, 40)} ${Math.round(box.width)}x${Math.round(box.height)}`);
        }
      }
    }
    return { overflow: document.documentElement.scrollWidth - window.innerWidth, small };
  });
  expect(layout.overflow, `horizontal scrolling on ${screen}`).toBeLessThanOrEqual(0);
  expect(layout.small, `controls under 44 px on ${screen}`).toEqual([]);
}
