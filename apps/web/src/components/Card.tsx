import React from 'react';

export interface CardProps {
  children: React.ReactNode;
  className?: string;
  'aria-label'?: string;
}

/** Surface container with consistent border and elevation. */
export const Card: React.FC<CardProps> = ({
  children,
  className = '',
  'aria-label': ariaLabel,
}) => (
  <div className={`card ${className}`.trim()} aria-label={ariaLabel}>
    {children}
  </div>
);

export interface SectionProps {
  title: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  headingLevel?: 'h2' | 'h3';
}

/** Titled section wrapper with optional header actions. */
export const Section: React.FC<SectionProps> = ({
  title,
  actions,
  children,
  headingLevel = 'h2',
}) => {
  const Heading = headingLevel;
  return (
    <section className="card stack-sm" aria-label={title}>
      <div className="row-between">
        <Heading style={{ margin: 0, fontSize: '1.05rem' }}>{title}</Heading>
        {actions}
      </div>
      {children}
    </section>
  );
};
