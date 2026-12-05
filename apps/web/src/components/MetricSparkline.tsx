import React from 'react';

interface MetricPoint {
  label?: string;
  value: number;
}

interface MetricSparklineProps {
  title: string;
  points: MetricPoint[];
  unit?: string;
}

export const MetricSparkline: React.FC<MetricSparklineProps> = ({
  title,
  points,
  unit = '',
}) => {
  if (points.length === 0) return null;

  const width = 320;
  const height = 72;
  const pad = 8;
  const values = points.map((p) => p.value);
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const span = maxVal - minVal || 1;

  const coords = points.map((pt, i) => {
    const x =
      points.length === 1
        ? width / 2
        : pad + (i / (points.length - 1)) * (width - pad * 2);
    const y =
      height - pad - ((pt.value - minVal) / span) * (height - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const latest = values[values.length - 1] ?? 0;

  return (
    <figure style={{ margin: '0.5rem 0' }}>
      <figcaption style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
        {title} — latest: <strong>{latest.toFixed(2)}{unit}</strong> (min{' '}
        {minVal.toFixed(2)}, max {maxVal.toFixed(2)})
      </figcaption>
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${title} sparkline`}
        style={{
          border: '1px solid var(--border-default)',
          borderRadius: '4px',
          background: 'var(--bg-subtle)',
          maxWidth: '100%',
        }}
      >
        <polyline
          fill="none"
          stroke="var(--primary)"
          strokeWidth="2"
          points={coords.join(' ')}
        />
      </svg>
    </figure>
  );
};
