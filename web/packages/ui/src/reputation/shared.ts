// What reputation's parts share: the queries every view reads under one cache
// key (['reputation', …]) so a sync, an approval or a post refreshes the
// reviews, the profile and the insights together; a profile, a reply and an
// edit followed while the worker has them (connecting, posting, applying); and
// the labels and colours of statuses and sentiments.
import { useQuery } from '@tanstack/react-query';
import type { ReputationEditStatus, ReputationReplyStatus, ReputationSentiment } from '@zer0/api';

import { call } from '../call';
import { useApi } from '../context';

const REPLY_DRAFT = { value: 'draft' as ReputationReplyStatus, label: 'Draft', color: 'gray' };
const EDIT_DRAFT = { value: 'draft' as ReputationEditStatus, label: 'Draft', color: 'gray' };

export const REPLY_STATUSES: { value: ReputationReplyStatus; label: string; color: string }[] = [
  REPLY_DRAFT,
  { value: 'approved', label: 'Approved', color: 'blue' },
  { value: 'posting', label: 'Posting', color: 'cyan' },
  { value: 'posted', label: 'Posted', color: 'green' },
  { value: 'failed', label: 'Failed', color: 'red' },
  { value: 'rejected', label: 'Rejected', color: 'orange' },
];

export const EDIT_STATUSES: { value: ReputationEditStatus; label: string; color: string }[] = [
  EDIT_DRAFT,
  { value: 'approved', label: 'Approved', color: 'blue' },
  { value: 'applying', label: 'Applying', color: 'cyan' },
  { value: 'applied', label: 'Applied', color: 'green' },
  { value: 'failed', label: 'Failed', color: 'red' },
  { value: 'rejected', label: 'Rejected', color: 'orange' },
];

export const SENTIMENTS: { value: ReputationSentiment; label: string; color: string }[] = [
  { value: 'positive', label: 'Positive', color: 'green' },
  { value: 'neutral', label: 'Neutral', color: 'gray' },
  { value: 'mixed', label: 'Mixed', color: 'yellow' },
  { value: 'negative', label: 'Negative', color: 'red' },
];

/** What a profile edit may change, as the platform takes it (reputation/google/plan.py EDITABLE). */
export const EDITABLE: { name: 'description' | 'website' | 'phone'; label: string; description: string }[] = [
  { name: 'description', label: 'Description', description: 'What the business is, at most 750 characters' },
  { name: 'website', label: 'Website', description: 'https://…' },
  { name: 'phone', label: 'Primary phone', description: 'The number customers call; additional numbers stay as they are' },
];

export const replyStatus = (value: string) => REPLY_STATUSES.find((s) => s.value === value) ?? REPLY_DRAFT;
export const editStatus = (value: string) => EDIT_STATUSES.find((s) => s.value === value) ?? EDIT_DRAFT;
export const sentimentOf = (value?: string | null) => SENTIMENTS.find((s) => s.value === value);
export const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleString() : '—');
export const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString() : '—');
/** A rating as stars a screen reader reads as words. */
export const stars = (n: number) => (n ? '★'.repeat(n) + '☆'.repeat(5 - n) : 'no rating');
export const starsLabel = (n: number) => (n ? `${n} of 5 stars` : 'no rating');

export function useProfiles(siteId?: number) {
  const api = useApi();
  return useQuery({
    queryKey: ['reputation', 'profiles', siteId ?? null],
    queryFn: () => call(api.GET('/api/v2/reputation/profiles/', { params: { query: { site: siteId, page_size: 200 } } })),
  });
}

export function useProfile(id: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['reputation', 'profile', id],
    queryFn: () => call(api.GET('/api/v2/reputation/profiles/{public_id}/', { params: { path: { public_id: id } } })),
    // The worker is exchanging Google's code: follow the profile until it is connected or says why not.
    refetchInterval: (query) => (query.state.data?.connecting ? 1500 : false),
  });
}

export function useReview(id: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['reputation', 'review', id],
    queryFn: () => call(api.GET('/api/v2/reputation/reviews/{public_id}/', { params: { path: { public_id: id } } })),
  });
}

export function useReplies(reviewId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['reputation', 'replies', reviewId],
    queryFn: () => call(api.GET('/api/v2/reputation/replies/', { params: { query: { review: reviewId, page_size: 50 } } })),
    refetchInterval: (query) => (query.state.data?.results.some((r) => r.status === 'posting') ? 1500 : false),
  });
}
