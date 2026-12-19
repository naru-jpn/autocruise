// Reject local changes too: a small modal button can occupy very few pixels.
export function same(a: Uint8ClampedArray, b: Uint8ClampedArray) {
  let count = 0;
  for (let i = 0; i < a.length; i += 4) {
    if (
      Math.abs(a[i]! - b[i]!) + Math.abs(a[i + 1]! - b[i + 1]!) + Math.abs(a[i + 2]! - b[i + 2]!) > 75 &&
      ++count > 6
    )
      return false;
  }
  return true;
}

// Resizing a compressed stream and a screenshot can alias text differently.
// A close match can offer review choices, never authorize automatic insertion.
export function closeForReview(a: Uint8ClampedArray, b: Uint8ClampedArray) {
  if (a.length !== b.length || !a.length) return false;
  let count = 0;
  for (let i = 0; i < a.length; i += 4) {
    const delta = Math.abs(a[i]! - b[i]!) + Math.abs(a[i + 1]! - b[i + 1]!) + Math.abs(a[i + 2]! - b[i + 2]!);
    if (delta > 240 || (delta > 75 && ++count > a.length / 200)) return false;
  }
  return true;
}

// iOS USB video substitutes a presentation clock and battery. Only offer
// manual suggestions below that strip. Never use this comparison for insertion.
export const iosStatusRows = 8;
export function iosReviewMatch(a: Uint8ClampedArray, b: Uint8ClampedArray) {
  const offset = iosStatusRows * 64 * 4;
  return a.length === 112 * 64 * 4 && closeForReview(a.subarray(offset), b.subarray(offset));
}
