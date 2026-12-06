// Reviews: every Google review of the profiles a person sees, newest first,
// filtered by profile, rating, whether the business replied, the agent's
// sentiment and its "needs a person" flag — with the reply waiting for each.
// Opening one asks the host to go to it, so a review's panel has an address.
import { Alert, Anchor, Badge, Checkbox, Group, Loader, MultiSelect, Select, Table, Text } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { call, errorText } from '../call';
import { useApi, useGo } from '../context';
import { day, replyStatus, SENTIMENTS, sentimentOf, stars, starsLabel, useProfiles } from './shared';

export function Reviews({ siteId }: { siteId?: number }) {
  const api = useApi();
  const go = useGo();
  const profiles = useProfiles(siteId);
  const [profile, setProfile] = useState<string | null>(null);
  const [ratings, setRatings] = useState<string[]>([]);
  const [sentiment, setSentiment] = useState<string | null>(null);
  const [unanswered, setUnanswered] = useState(false);
  const [attention, setAttention] = useState(false);
  const query = {
    site: siteId,
    profile: profile ?? undefined,
    stars: ratings as ('1' | '2' | '3' | '4' | '5')[],
    sentiment: (sentiment ?? undefined) as 'positive' | 'neutral' | 'mixed' | 'negative' | undefined,
    gone: false,
    ...(unanswered ? { unanswered: true } : {}),
    ...(attention ? { attention: true } : {}),
    page_size: 200,
  };
  const reviews = useQuery({
    queryKey: ['reputation', 'reviews', query],
    queryFn: () => call(api.GET('/api/v2/reputation/reviews/', { params: { query } })),
  });
  return (
    <>
      <Group align="flex-end">
        <Select
          label="Profile"
          placeholder="Every profile"
          data={(profiles.data?.results ?? []).map((p) => ({ value: p.id, label: p.name }))}
          value={profile}
          onChange={setProfile}
          clearable
          w={220}
        />
        <MultiSelect
          label="Rating"
          placeholder="Every rating"
          data={['5', '4', '3', '2', '1'].map((n) => ({ value: n, label: `${n} stars` }))}
          value={ratings}
          onChange={setRatings}
          clearable
          w={220}
        />
        <Select
          label="Sentiment"
          placeholder="Any"
          data={SENTIMENTS.map((s) => ({ value: s.value, label: s.label }))}
          value={sentiment}
          onChange={setSentiment}
          clearable
          w={160}
        />
        <Checkbox label="Not replied to" checked={unanswered} onChange={(e) => setUnanswered(e.currentTarget.checked)} mb={8} />
        <Checkbox label="Needs a person" checked={attention} onChange={(e) => setAttention(e.currentTarget.checked)} mb={8} />
      </Group>
      {reviews.isPending ? <Loader /> : null}
      {reviews.isError ? <Alert color="red">{errorText(reviews.error)}</Alert> : null}
      {reviews.isSuccess && reviews.data.results.length === 0 ? (
        <Text c="dimmed">
          No reviews here. Connect a profile under Profiles and sync it — reviews arrive with every sync, and the platform syncs each
          connected profile hourly.
        </Text>
      ) : null}
      {reviews.isSuccess && reviews.data.results.length > 0 ? (
        <Table highlightOnHover aria-label="Reviews">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Rating</Table.Th>
              <Table.Th>Review</Table.Th>
              <Table.Th>Sentiment</Table.Th>
              <Table.Th>Reply</Table.Th>
              <Table.Th>Written</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {reviews.data.results.map((review) => {
              const feeling = sentimentOf(review.analysis?.sentiment);
              return (
                <Table.Tr key={review.id}>
                  <Table.Td>
                    <Text span aria-label={starsLabel(review.rating)} c="yellow.7">
                      {stars(review.rating)}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Anchor component="button" type="button" onClick={() => go({ to: 'reputation-review', id: review.id })} ta="left">
                      {review.comment ? review.comment.slice(0, 120) + (review.comment.length > 120 ? '…' : '') : '(a rating with no text)'}
                    </Anchor>
                    <Text size="xs" c="dimmed">
                      {review.reviewer || 'A Google user'} · {review.profile_name}
                      {review.featured ? ' · shown on the site' : ''}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Group gap={4}>
                      {feeling ? <Badge color={feeling.color}>{feeling.label}</Badge> : <Text size="sm" c="dimmed">not read</Text>}
                      {review.analysis?.needs_attention && !review.reply ? (
                        <Badge color="red" variant="light">
                          needs a person
                        </Badge>
                      ) : null}
                    </Group>
                  </Table.Td>
                  <Table.Td>
                    {review.reply ? (
                      <Badge color="green" variant="light">
                        replied
                      </Badge>
                    ) : review.waiting ? (
                      <Badge color={replyStatus(review.waiting.status).color}>{replyStatus(review.waiting.status).label}</Badge>
                    ) : (
                      <Text size="sm" c="dimmed">
                        none
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{day(review.created)}</Text>
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      ) : null}
      {reviews.data && reviews.data.count > reviews.data.results.length ? (
        <Text size="sm" c="dimmed">
          Showing {reviews.data.results.length} of {reviews.data.count}: narrow the filters to see the rest.
        </Text>
      ) : null}
    </>
  );
}
