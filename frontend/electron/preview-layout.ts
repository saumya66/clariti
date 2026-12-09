export interface PreviewRect { x: number; y: number; width: number; height: number }
export interface PreviewSize { width: number; height: number }

/** Size the image itself: no reserved title/footer gutters. */
export function previewLayout(frame: PreviewSize, work: PreviewRect, current?: PreviewRect, resetSize = false) {
  if (![frame.width, frame.height, work.width, work.height].every(n => Number.isFinite(n) && n > 0)) throw new Error('Invalid preview dimensions');
  const aspectRatio = frame.width / frame.height;
  const margin = Math.min(20, work.width / 10, work.height / 10);
  const maxWidth = Math.max(1, work.width - margin * 2), maxHeight = Math.max(1, work.height - margin * 2);
  const fit = (width: number, maxH = maxHeight) => {
    const scale = Math.min(1, maxWidth / width, maxH * aspectRatio / width);
    return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(width * scale / aspectRatio)) };
  };
  const minimum = fit(Math.max(128, 64 * aspectRatio));
  const desiredWidth = current && !resetSize ? Math.sqrt(current.width * current.height * aspectRatio) : 560;
  const size = fit(Math.max(minimum.width, desiredWidth), current && !resetSize ? maxHeight : Math.min(640, maxHeight));
  const left = work.x + margin, top = work.y + margin;
  const right = work.x + work.width - margin, bottom = work.y + work.height - margin;
  let x = right - size.width, y = bottom - size.height;
  if (current) {
    // Retain the nearer edges when a portrait app becomes landscape.
    x = current.x - left < right - current.x - current.width ? current.x : current.x + current.width - size.width;
    y = current.y - top < bottom - current.y - current.height ? current.y : current.y + current.height - size.height;
  }
  const bounds = { ...size, x: Math.round(Math.max(left, Math.min(x, right - size.width))), y: Math.round(Math.max(top, Math.min(y, bottom - size.height))) };
  return { bounds, minimum: { width: Math.min(minimum.width, size.width), height: Math.min(minimum.height, size.height) }, aspectRatio };
}
