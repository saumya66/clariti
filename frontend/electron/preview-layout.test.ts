import test from 'node:test';
import assert from 'node:assert/strict';
import { previewLayout, type PreviewRect } from './preview-layout';

const desktop = { x: 0, y: 25, width: 1512, height: 900 };
function within(bounds: PreviewRect, area: PreviewRect) {
  assert(bounds.x >= area.x && bounds.y >= area.y);
  assert(bounds.x + bounds.width <= area.x + area.width);
  assert(bounds.y + bounds.height <= area.y + area.height);
}
test('portrait, landscape, square and ultrawide windows retain their image geometry', () => {
  for (const [width, height] of [[400, 900], [1600, 900], [800, 800], [1600, 400], [80, 1600]]) {
    const result = previewLayout({ width, height }, desktop);
    within(result.bounds, desktop);
    const { width: w, height: h } = result.bounds;
    assert(Math.min(Math.abs(w - h * width / height), Math.abs(h - w * height / width)) <= 1);
    assert(result.minimum.width <= w && result.minimum.height <= h);
  }
});
test('ordinary frame updates preserve user sizing; Fit restores the preferred size', () => {
  const current = { x: 100, y: 100, width: 200, height: 450 };
  assert.deepEqual(previewLayout({ width: 400, height: 900 }, desktop, current).bounds, current);
  assert(previewLayout({ width: 400, height: 900 }, desktop, current, true).bounds.height > current.height);
});
test('orientation changes retain the nearer desktop edges', () => {
  const current = { x: 1120, y: 200, width: 280, height: 630 };
  const { bounds } = previewLayout({ width: 1600, height: 900 }, desktop, current);
  assert.equal(bounds.x + bounds.width, current.x + current.width);
  assert.equal(bounds.y + bounds.height, current.y + current.height);
  within(bounds, desktop);
});
test('small displays, negative monitor origins and disconnected displays stay bounded', () => {
  for (const area of [{ x: -1920, y: -1080, width: 1920, height: 1040 }, { x: 0, y: 0, width: 240, height: 180 }]) {
    for (const frame of [{ width: 400, height: 900 }, { width: 2000, height: 40 }]) {
      within(previewLayout(frame, area, { x: 8000, y: 3000, width: 600, height: 400 }).bounds, area);
    }
  }
});
test('invalid capture dimensions never reach native window sizing', () => {
  for (const width of [0, -1, NaN, Infinity]) assert.throws(() => previewLayout({ width, height: 100 }, desktop));
});
