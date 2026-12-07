// Insights: what the reviews say, counted by the platform (reputation/
// insights.py) — the average and its spread, how often and how fast the
// business replies, what waits and for how long, month by month, and, from the
// reputation agent's readings, the sentiment and topics across them, and the
// words customers use most. One profile's, or every profile's a person sees.
import { Alert, Badge, Group, Loader, Paper, Progress, Select, SimpleGrid, Stack, Table, Text, Title } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import type { ReputationInsights } from '@zer0/api';
import { useState } from 'react';

import { call, errorText } from '../call';
import { useApi } from '../context';
import { SENTIMENTS, useProfiles } from './shared';

const show = (value: number | null | undefined, suffix = '') => (value == null ? '—' : `${value}${suffix}`);
/** Hours as a person reads a wait: minutes under an hour, hours under two days, else days. */
const waited = (hours: number | null | undefined) =>
  hours == null ? '—' : hours < 1 ? `${Math.max(1, Math.round(hours * 60))} min` : hours < 48 ? `${Math.round(hours)} h` : `${Math.round(hours / 24)} days`;

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Paper withBorder p="sm">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text size="xl" fw={600}>
        {value}
      </Text>
      {hint ? (
        <Text size="xs" c="dimmed">
          {hint}
        </Text>
      ) : null}
    </Paper>
  );
}

export function Insights({ siteId }: { siteId?: number }) {
  const api = useApi();
  const profiles = useProfiles(siteId);
  const [profile, setProfile] = useState<string | null>(null);
  const insights = useQuery({
    queryKey: ['reputation', 'insights', siteId ?? null, profile],
    queryFn: () =>
      profile
        ? call(api.GET('/api/v2/reputation/profiles/{public_id}/insights/', { params: { path: { public_id: profile } } }))
        : call(api.GET('/api/v2/reputation/insights/', { params: { query: { site: siteId } } })),
  });
  return (
    <Stack>
      <Select
        label="Profile"
        placeholder="Every profile"
        data={(profiles.data?.results ?? []).map((p) => ({ value: p.id, label: p.name }))}
        value={profile}
        onChange={setProfile}
        clearable
        w={260}
      />
      {insights.isPending ? <Loader /> : null}
      {insights.isError ? <Alert color="red">{errorText(insights.error)}</Alert> : null}
      {insights.data ? <Figures data={insights.data} /> : null}
    </Stack>
  );
}

function Figures({ data }: { data: ReputationInsights }) {
  if (data.count === 0) return <Text c="dimmed">No reviews to count yet.</Text>;
  const most = Math.max(...Object.values(data.distribution), 1);
  return (
    <Stack>
      <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }}>
        <Tile label="Average rating" value={show(data.average)} hint={`${data.count} review(s)`} />
        <Tile label="Replied to" value={data.response_rate == null ? '—' : `${Math.round(data.response_rate * 100)}%`} hint={`${data.replied} of ${data.count}`} />
        <Tile label="Median time to reply" value={waited(data.median_reply_hours)} />
        <Tile label="Waiting for a reply" value={String(data.unanswered)} hint={`${data.unanswered_negative} of them 1–2 stars`} />
        <Tile label="Oldest waiting" value={show(data.oldest_unanswered_days, ' days')} />
        <Tile label="Needs a person" value={String(data.needs_attention)} hint="flagged by the agent, not replied to" />
      </SimpleGrid>

      <Title order={5}>Ratings</Title>
      <Stack gap={4} maw={480}>
        {['5', '4', '3', '2', '1'].map((n) => (
          <Group key={n} gap="xs" wrap="nowrap">
            <Text size="sm" w={56}>
              {n} {n === '1' ? 'star' : 'stars'}
            </Text>
            <Progress value={(100 * (data.distribution[n] ?? 0)) / most} style={{ flex: 1 }} aria-label={`${n} ${n === '1' ? 'star' : 'stars'}: ${data.distribution[n] ?? 0}`} />
            <Text size="sm" w={32} ta="right">
              {data.distribution[n] ?? 0}
            </Text>
          </Group>
        ))}
      </Stack>

      <Title order={5}>Sentiment</Title>
      {data.analysed ? (
        <Group gap="xs">
          {SENTIMENTS.map((s) => (
            <Badge key={s.value} color={s.color} variant="light">
              {s.label}: {data.sentiment[s.value] ?? 0}
            </Badge>
          ))}
          <Text size="xs" c="dimmed">
            from the agent’s reading of {data.analysed} of {data.count}
          </Text>
        </Group>
      ) : (
        <Text size="sm" c="dimmed">
          The agent has read none of these reviews yet: a profile’s “Read the unread reviews with AI”.
        </Text>
      )}

      {data.topics.length ? (
        <>
          <Title order={5}>Topics</Title>
          <Table aria-label="Topics">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Topic</Table.Th>
                <Table.Th>Reviews</Table.Th>
                <Table.Th>Their average</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.topics.map((t) => (
                <Table.Tr key={t.topic}>
                  <Table.Td>{t.topic}</Table.Td>
                  <Table.Td>{t.count}</Table.Td>
                  <Table.Td>{show(t.average)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </>
      ) : null}

      <Title order={5}>Month by month</Title>
      <Table aria-label="Month by month">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Month</Table.Th>
            <Table.Th>Reviews</Table.Th>
            <Table.Th>Average</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {data.by_month.map((m) => (
            <Table.Tr key={m.month}>
              <Table.Td>{m.month}</Table.Td>
              <Table.Td>{m.count}</Table.Td>
              <Table.Td>{show(m.average)}</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>

      {data.keywords.length ? (
        <>
          <Title order={5}>Words customers use</Title>
          <Group gap="xs">
            {data.keywords.map((w) => (
              <Badge key={w.word} variant="outline">
                {w.word} · {w.count}
              </Badge>
            ))}
          </Group>
        </>
      ) : null}
    </Stack>
  );
}
