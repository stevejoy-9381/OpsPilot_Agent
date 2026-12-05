import React from 'react';
import { Link } from 'react-router-dom';

export const NotFoundPage: React.FC = () => (
  <section className="card stack-md" style={{ maxWidth: '560px', margin: '2rem auto' }}>
    <h1 style={{ margin: 0 }}>404 — Resource Not Found</h1>
    <p style={{ margin: 0 }}>
      The requested run, plan, or evidence item does not exist or is not
      accessible in your tenant.
    </p>
    <div>
      <Link to="/runs" className="btn btn-primary">
        Return to Run List
      </Link>
    </div>
  </section>
);

export const ForbiddenPage: React.FC<{ message?: string }> = ({ message }) => (
  <section className="card stack-md" style={{ maxWidth: '560px', margin: '2rem auto' }}>
    <h1 style={{ margin: 0 }}>403 — Access Denied</h1>
    <p style={{ margin: 0 }}>
      {message ??
        'Your account role does not have permission to perform this action or view this resource.'}
    </p>
    <div>
      <Link to="/runs" className="btn btn-primary">
        Return to Run List
      </Link>
    </div>
  </section>
);
