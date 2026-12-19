import "@testing-library/jest-dom/vitest";
import { afterAll } from "vitest";

// Newer Node releases expose an empty built-in localStorage object when their
// storage file is unavailable.  It shadows jsdom's Storage implementation,
// so provide the browser-shaped fallback only for that test-environment case.
if (typeof globalThis.localStorage?.getItem !== "function") {
  const values = new Map<string, string>();
  const fallbackStorage: Storage = {
    get length() {
      return values.size;
    },
    clear() {
      values.clear();
    },
    getItem(key) {
      return values.get(String(key)) ?? null;
    },
    key(index) {
      return [...values.keys()][index] ?? null;
    },
    removeItem(key) {
      values.delete(String(key));
    },
    setItem(key, value) {
      values.set(String(key), String(value));
    },
  };
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: fallbackStorage,
  });
}

// CodeMirror measures text ranges in jsdom; jsdom lacks these Range layout
// methods, so provide inert empty rectangles.
let restoreRangeLayout: (() => void) | null = null;
if (typeof Range !== "undefined") {
  const descriptors: Array<[keyof Range, PropertyDescriptor | undefined]> = [];
  if (typeof Range.prototype.getClientRects !== "function") {
    descriptors.push([
      "getClientRects",
      Object.getOwnPropertyDescriptor(Range.prototype, "getClientRects"),
    ]);
    Object.defineProperty(Range.prototype, "getClientRects", {
      configurable: true,
      writable: true,
      enumerable: false,
      value: function () {
        return [] as unknown as DOMRectList;
      },
    });
  }
  if (typeof Range.prototype.getBoundingClientRect !== "function") {
    descriptors.push([
      "getBoundingClientRect",
      Object.getOwnPropertyDescriptor(Range.prototype, "getBoundingClientRect"),
    ]);
    Object.defineProperty(Range.prototype, "getBoundingClientRect", {
      configurable: true,
      writable: true,
      enumerable: false,
      value: function () {
        return {
          x: 0,
          y: 0,
          top: 0,
          left: 0,
          right: 0,
          bottom: 0,
          width: 0,
          height: 0,
          toJSON: () => ({}),
        } as DOMRect;
      },
    });
  }
  if (descriptors.length > 0) {
    restoreRangeLayout = () => {
      for (const [key, descriptor] of descriptors) {
        if (descriptor) {
          Object.defineProperty(Range.prototype, key, descriptor);
        } else {
          delete (Range.prototype as unknown as Record<string, unknown>)[key];
        }
      }
    };
  }
}
afterAll(() => {
  restoreRangeLayout?.();
});
