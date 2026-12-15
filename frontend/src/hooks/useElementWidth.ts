import { useCallback, useEffect, useState } from "react";

/**
 * 要素の幅(px)を ResizeObserver で購読する。
 * 計測できない間（要素未付着・初回描画・ResizeObserver 非対応環境）は null。
 * コールバック ref を使うことで、条件付き描画で要素が後から付着するケースにも追随する。
 */
export function useElementWidth<T extends HTMLElement>() {
  const [element, setElement] = useState<T | null>(null);
  const [width, setWidth] = useState<number | null>(null);

  const ref = useCallback((node: T | null) => {
    setElement(node);
  }, []);

  useEffect(() => {
    if (!element) {
      setWidth(null);
      return;
    }
    const measure = () => {
      const next = element.getBoundingClientRect().width;
      setWidth((current) => {
        const value = Math.round(next);
        return current === value ? current : value;
      });
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);

  return { ref, width };
}
