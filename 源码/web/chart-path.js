// Points in one continuous run, ordered from left to right in SVG coordinates.
function smoothChartPath(points) {
  if (!points.length) return "";
  let path = "M" + points[0].join(" ");
  if (points.length === 1) return path;

  const slopes = points.slice(1).map(([x, y], i) =>
    (y - points[i][1]) / (x - points[i][0]));
  const tangents = points.map((_, i) => {
    if (i === 0) return slopes[0];
    if (i === slopes.length) return slopes[i - 1];
    const left = slopes[i - 1], right = slopes[i];
    // A horizontal tangent rounds extrema. Else use the gentler adjacent
    // slope to keep both controls within the observed interval.
    return Math.sign(left) === Math.sign(right)
      ? Math.sign(left) * Math.min(Math.abs(left), Math.abs(right))
      : 0;
  });
  for (let i = 1; i < points.length; i++) {
    const [x0, y0] = points[i - 1], [x1, y1] = points[i];
    const dx = (x1 - x0) / 3;
    path += "C" + [x0 + dx, y0 + tangents[i - 1] * dx, x1 - dx, y1 - tangents[i] * dx, x1, y1].join(" ");
  }
  return path;
}
