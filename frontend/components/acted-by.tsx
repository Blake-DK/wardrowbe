'use client';

import { useTranslations } from 'next-intl';
import { useFamily } from '@/lib/hooks/use-family';

export type ActedByKind =
  | 'accepted'
  | 'rejected'
  | 'skipped'
  | 'answered'
  | 'feedback'
  | 'logged'
  | 'rated';

// "Accepted by Sam": who really did it when a family member switched to the owner (Switch
// person). The backend sends their id only then, so nothing shows when the owner did it.
export function ActedBy({
  id,
  kind,
  className = 'text-xs text-muted-foreground',
}: {
  id?: string | null;
  kind: ActedByKind;
  className?: string;
}) {
  if (!id) return null;
  return <ActedByName id={id} kind={kind} className={className} />;
}

function ActedByName({ id, kind, className }: { id: string; kind: ActedByKind; className: string }) {
  const t = useTranslations('common.actedBy');
  const { data: family } = useFamily();
  const name = family?.members.find((m) => m.id === id)?.display_name ?? t('someone');
  return <span className={className}>{t(kind, { name })}</span>;
}

// Accept and Dismiss also write feedback (with the reason), and the answer has its own "by" line,
// so the feedback's line shows only when the feedback says more: a rating, a comment or a wear.
export function feedbackGivenBy(
  feedback?: {
    given_by_id?: string | null;
    rating?: number | null;
    comment?: string | null;
    worn_at?: string | null;
  } | null
): string | null {
  if (!feedback || !(feedback.rating || feedback.comment || feedback.worn_at)) return null;
  return feedback.given_by_id ?? null;
}

export function answerKind(status: string): ActedByKind {
  return status === 'accepted' || status === 'rejected' || status === 'skipped'
    ? status
    : 'answered';
}
