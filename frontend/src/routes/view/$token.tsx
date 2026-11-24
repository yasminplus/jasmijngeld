import { useEffect, useState } from 'react';
import { createFileRoute } from '@tanstack/react-router';

import { GhostGroupView } from '@/components/groups/ghost-view';
import { Brand } from '@/components/Brand';
import { type GhostSnapshot, getGhostView } from '@/services/groups';

export const Route = createFileRoute('/view/$token')({
  component: GhostView,
});

// the ghost's public view link (/view/<token>): outside the dashboard
// layout, no session needed, the token is the whole credential.
// unknown, rotated-away or expired token all answer 404
// indistinguishably, so there is one generic "not valid" state
function GhostView() {
  const { token } = Route.useParams();
  const [snapshot, setSnapshot] = useState<GhostSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [invalid, setInvalid] = useState(false);

  useEffect(() => {
    getGhostView(token)
      .then(setSnapshot)
      .catch(() => setInvalid(true))
      .finally(() => setLoading(false));
  }, [token]);

  return (
    <div className="mx-auto flex min-h-screen w-full max-w-[1080px] flex-col px-6 py-10">
      <header className="mb-8 flex flex-col items-center gap-1">
        <Brand size="text-3xl" pb="" />
        <p className="font-mono text-[11px] text-faint">shared expenses · read-only view</p>
      </header>

      <main className="flex-1">
        {loading ? (
          <div className="flex flex-col gap-5">
            <div className="h-8 w-48 animate-pulse self-center rounded-lg bg-card-2" />
            <div className="grid grid-cols-[1fr_268px] items-start gap-5">
              <div className="flex flex-col gap-5">
                <div className="h-32 animate-pulse rounded-lg bg-card-2" />
                <div className="h-64 animate-pulse rounded-lg bg-card-2" />
              </div>
              <div className="flex flex-col gap-5">
                <div className="h-40 animate-pulse rounded-lg bg-card-2" />
                <div className="h-72 animate-pulse rounded-lg bg-card-2" />
              </div>
            </div>
          </div>
        ) : invalid || !snapshot ? (
          <div className="flex flex-col items-center gap-2 pt-16 text-center">
            <p className="font-display text-xl">This link is not valid</p>
            <p className="max-w-sm text-[13px] text-dim">
              The view link may have been replaced by a newer one, or the
              group may have removed your access. Ask a member of the group
              for a fresh link.
            </p>
          </div>
        ) : (
          <GhostGroupView snapshot={snapshot} />
        )}
      </main>
    </div>
  );
}
