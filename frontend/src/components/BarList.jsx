/**
 * Horizontal bars for a few counts. Each item is { key?, label, value, note? }.
 * Bars are scaled to `max` when given (for shares of a total), otherwise to the largest value.
 */
export default function BarList({ items, max, label }) {
  const scale = max ?? Math.max(0, ...items.map(item => item.value));
  return (
    <ul className="bar-list" aria-label={label}>
      {items.map(item => {
        const share = scale > 0 ? Math.min(100, (item.value / scale) * 100) : 0;
        return (
          <li key={item.key ?? item.label}>
            <span className="bar-label" title={item.label}>{item.label}</span>
            <span className="bar-track" aria-hidden="true"><i style={{ width: `${share}%` }} /></span>
            <b className="bar-value">{item.value}{item.note && <small>{item.note}</small>}</b>
          </li>
        );
      })}
    </ul>
  );
}
