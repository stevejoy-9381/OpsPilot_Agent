import React from 'react';

export interface KeyValueItem {
  key: string;
  value: React.ReactNode;
  mono?: boolean;
}

export interface KeyValueListProps {
  items: KeyValueItem[];
}

/** Accessible definition-list layout for structured verified facts. */
export const KeyValueList: React.FC<KeyValueListProps> = ({ items }) => (
  <dl className="kv-list">
    {items.map((item) => (
      <React.Fragment key={item.key}>
        <dt>{item.key}</dt>
        <dd className={item.mono ? 'mono' : undefined}>{item.value}</dd>
      </React.Fragment>
    ))}
  </dl>
);
