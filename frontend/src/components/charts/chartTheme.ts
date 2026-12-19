/** Canvas APIs require resolved colors; CSS custom-property strings are not colors. */
export function readChartTheme(container: HTMLElement) {
  const style = getComputedStyle(container);
  const value = (name: string) => style.getPropertyValue(name).trim();
  const colors = new Map<string, string>();
  const resolveColor = (color: string) => {
    if (!color.startsWith("var(")) return color;
    const cached = colors.get(color);
    if (cached) return cached;
    const resolved = value(color.slice(4, -1));
    if (!resolved) throw new Error(`Missing chart color ${color}`);
    colors.set(color, resolved);
    return resolved;
  };
  return { panel: value("--panel"), raised: value("--raised"), ink: value("--ink"), muted: value("--muted"), line: value("--line"), accent: value("--accent"), font: value("--font-ui"), fontSize: parseFloat(value("--font-meta")), resolveColor };
}

export type ChartTheme = ReturnType<typeof readChartTheme>;

/** The maintained theme defines six-digit hex colors; canvas needs explicit alpha. */
export function chartColorWithAlpha(color: string, opacity: number) {
  if (!/^#[\da-f]{6}$/i.test(color)) throw new Error(`Expected resolved chart hex color: ${color}`);
  const rgb = [1, 3, 5].map(offset => parseInt(color.slice(offset, offset + 2), 16));
  return `rgba(${rgb.join(", ")}, ${opacity})`;
}
