// A review's panel: what the customer wrote (their words, shown as text), the
// business's reply on Google, the reputation agent's reading of it, and the
// reply waiting for it — drafted by a person or the agent, checked by the
// brand guard, approved by someone who may respond, then posted by the worker
// through every gate again (each blocker said in words; a person may lift the
// ones `forceable` marks, never approval or the switches). Choosing the review
// for the site's reviews file is here too.
import { Alert, Badge, Button, Checkbox, Group, Loader, Paper, Stack, Switch, Text, Textarea, Title } from '@mantine/core';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import type { ReputationReply, ReputationReview } from '@zer0/api';
import { useState } from 'react';

import { call, errorText } from '../call';
import { useApi } from '../context';
import { day, replyStatus, sentimentOf, stars, starsLabel, useReplies, useReview, when } from './shared';

const REPLY_MAX_BYTES = 4096;
const bytes = (text: string) => new TextEncoder().encode(text).length;

export function ReviewPanel({ reviewId }: { reviewId: string }) {
  const review = useReview(reviewId);
  if (review.isPending) return <Loader />;
  if (review.isError) return <Alert color="red">{errorText(review.error)}</Alert>;
  // Keyed on the reply on Google, so a reply that lands (posted here or found by a sync) folds the compose form away.
  return <Review key={review.data.replied ?? 'unanswered'} review={review.data} />;
}

function Review({ review }: { review: ReputationReview }) {
  const api = useApi();
  const qc = useQueryClient();
  const replies = useReplies(review.id);
  const refresh = () => qc.invalidateQueries({ queryKey: ['reputation'] });
  const path = { params: { path: { public_id: review.id } } };
  const ask = useMutation({
    mutationFn: (draft: boolean) => call(api.POST('/api/v2/reputation/reviews/{public_id}/ask/', { ...path, body: { draft } })),
    // The agent runs on the worker: read the review again once it had time to answer.
    onSuccess: () => setTimeout(() => void refresh(), 2500),
  });
  const feature = useMutation({
    mutationFn: (featured: boolean) => call(api.POST('/api/v2/reputation/reviews/{public_id}/feature/', { ...path, body: { featured } })),
    onSuccess: refresh,
  });
  const [text, setText] = useState('');
  // A review the business already answered offers a new reply on request, not a form under the answer.
  const [composing, setComposing] = useState(!review.reply);
  const write = useMutation({
    mutationFn: () => call(api.POST('/api/v2/reputation/replies/', { body: { review: review.id, text } })),
    onSuccess: () => {
      setText('');
      void refresh();
    },
  });
  const feeling = sentimentOf(review.analysis?.sentiment);
  const waiting = replies.data?.results.find((r) => ['draft', 'approved', 'posting', 'failed'].includes(r.status));
  const history = replies.data?.results.filter((r) => r !== waiting) ?? [];
  const failure = ask.error ?? feature.error ?? write.error;

  return (
    <Stack>
      <Group gap="xs">
        <Text span size="lg" c="yellow.7" aria-label={starsLabel(review.rating)}>
          {stars(review.rating)}
        </Text>
        <Text size="sm" c="dimmed">
          {review.reviewer || 'A Google user'} · {day(review.created)} · {review.profile_name}
        </Text>
        {review.gone ? <Badge color="gray">no longer on Google</Badge> : null}
      </Group>
      <Paper withBorder p="sm">
        <Text style={{ whiteSpace: 'pre-wrap' }}>{review.comment || '(a rating with no text)'}</Text>
      </Paper>
      {failure ? <Alert color="red">{errorText(failure)}</Alert> : null}

      <Title order={5}>What it says</Title>
      {review.analysis ? (
        <Stack gap={4}>
          <Group gap="xs">
            {feeling ? <Badge color={feeling.color}>{feeling.label}</Badge> : null}
            {review.analysis.needs_attention ? <Badge color="red">needs a person</Badge> : null}
            {review.analysis.topics.map((t) => (
              <Badge key={t} variant="outline">
                {t}
              </Badge>
            ))}
          </Group>
          <Text size="sm">{review.analysis.summary}</Text>
          <Text size="xs" c="dimmed">
            Read by the reputation agent {when(review.analyzed_at)} — a reading for you, never sent anywhere.
          </Text>
        </Stack>
      ) : (
        <Text size="sm" c="dimmed">
          The agent has not read this review{review.analyzed_at ? ' since its author changed it' : ''}.
        </Text>
      )}

      <Title order={5}>The business’s reply on Google</Title>
      {review.reply ? (
        <Paper withBorder p="sm">
          <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
            {review.reply}
          </Text>
          <Text size="xs" c="dimmed">
            {when(review.replied)}
            {review.reply_state ? ` · ${review.reply_state.toLowerCase()}` : ''}
          </Text>
        </Paper>
      ) : (
        <Text size="sm" c="dimmed">
          No reply yet.
        </Text>
      )}

      <Title order={5}>Reply</Title>
      {replies.isPending ? <Loader size="sm" /> : null}
      {waiting ? <ReplyEditor key={waiting.updated_at} reply={waiting} /> : null}
      {!waiting && !review.gone && !composing ? (
        <Group>
          <Button variant="default" onClick={() => setComposing(true)}>
            Write a new reply
          </Button>
        </Group>
      ) : null}
      {!waiting && !review.gone && composing ? (
        <Stack gap="xs">
          <Group>
            <Button loading={ask.isPending} onClick={() => ask.mutate(true)}>
              Draft a reply with AI
            </Button>
            <Button variant="default" loading={ask.isPending} onClick={() => ask.mutate(false)}>
              Read it with AI
            </Button>
          </Group>
          {ask.isSuccess ? (
            <Text size="sm" c="dimmed">
              The reputation agent is on it; its reading and draft appear here when it finishes.
            </Text>
          ) : null}
          <Textarea
            label="Or write one"
            description={`${bytes(text)} of ${REPLY_MAX_BYTES} bytes Google takes`}
            autosize
            minRows={3}
            value={text}
            onChange={(e) => setText(e.currentTarget.value)}
          />
          <Group>
            <Button variant="light" disabled={!text.trim()} loading={write.isPending} onClick={() => write.mutate()}>
              Save as a draft
            </Button>
          </Group>
        </Stack>
      ) : null}
      {history.length ? (
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            Earlier replies
          </Text>
          {history.map((r) => (
            <Text key={r.id} size="xs" c="dimmed">
              {replyStatus(r.status).label} · {when(r.updated_at)} · {r.text.slice(0, 80)}
              {r.reason ? ` — ${r.reason}` : ''}
            </Text>
          ))}
        </Stack>
      ) : null}

      <Title order={5}>On the site</Title>
      <Switch
        label="Show this review in the site’s reviews file"
        checked={review.featured}
        disabled={review.gone && !review.featured}
        onChange={(e) => feature.mutate(e.currentTarget.checked)}
      />
    </Stack>
  );
}

function ReplyEditor({ reply }: { reply: ReputationReply }) {
  const api = useApi();
  const qc = useQueryClient();
  const [text, setText] = useState(reply.text);
  const [force, setForce] = useState(false);
  const [reason, setReason] = useState('');
  const path = { params: { path: { public_id: reply.id } } };
  const refresh = () => qc.invalidateQueries({ queryKey: ['reputation'] });
  const save = useMutation({
    mutationFn: () => call(api.PATCH('/api/v2/reputation/replies/{public_id}/', { ...path, body: { text } })),
    onSuccess: refresh,
  });
  const approve = useMutation({ mutationFn: () => call(api.POST('/api/v2/reputation/replies/{public_id}/approve/', path)), onSuccess: refresh });
  const reject = useMutation({
    mutationFn: () => call(api.POST('/api/v2/reputation/replies/{public_id}/reject/', { ...path, body: { reason } })),
    onSuccess: refresh,
  });
  const post = useMutation({
    mutationFn: () => call(api.POST('/api/v2/reputation/replies/{public_id}/post/', { ...path, body: { force } })),
    onSuccess: refresh,
  });
  const status = replyStatus(reply.status);
  const changed = text !== reply.text;
  const errors = reply.guard.filter((f) => f.level === 'error');
  const forceable = reply.blockers.filter((b) => b.forceable);
  const held = reply.blockers.filter((b) => !b.forceable || !force);
  const failure = save.error ?? approve.error ?? reject.error ?? post.error;
  return (
    <Stack gap="xs">
      <Group gap="xs">
        <Badge color={status.color}>{status.label}</Badge>
        <Text size="xs" c="dimmed">
          {reply.origin === 'agent' ? 'drafted by the reputation agent' : `drafted by ${reply.created_by ?? 'a person'}`}
          {reply.approved_by ? ` · approved by ${reply.approved_by} ${when(reply.approved_at)}` : ''}
        </Text>
      </Group>
      {reply.error ? <Alert color="red">{reply.error}</Alert> : null}
      {failure ? <Alert color="red">{errorText(failure)}</Alert> : null}
      <Textarea
        aria-label="The reply"
        description={`${bytes(text)} of ${REPLY_MAX_BYTES} bytes Google takes${changed && reply.status === 'approved' ? ' — saving sends it back to draft' : ''}`}
        autosize
        minRows={4}
        value={text}
        disabled={reply.status === 'posting'}
        onChange={(e) => setText(e.currentTarget.value)}
      />
      {reply.guard.length ? (
        <Stack gap={2}>
          {reply.guard.map((f, i) => (
            <Text key={i} size="xs" c={f.level === 'error' ? 'red' : 'dimmed'}>
              {f.level}: {f.message}
            </Text>
          ))}
        </Stack>
      ) : null}
      <Group>
        <Button variant="default" disabled={!changed} loading={save.isPending} onClick={() => save.mutate()}>
          Save
        </Button>
        {reply.status === 'draft' || reply.status === 'failed' ? (
          <Button disabled={changed || errors.length > 0} loading={approve.isPending} onClick={() => approve.mutate()}>
            Approve this text
          </Button>
        ) : null}
        {reply.status === 'approved' || reply.status === 'failed' ? (
          <Button color="green" disabled={changed || held.length > 0} loading={post.isPending} onClick={() => post.mutate()}>
            Post to Google
          </Button>
        ) : null}
      </Group>
      {reply.blockers.length ? (
        <Alert color="yellow" title="Before it can go">
          <Stack gap={2}>
            {reply.blockers.map((b) => (
              <Text key={b.code} size="sm">
                {b.message}
                {b.forceable ? ' (a person may lift this)' : ''}
              </Text>
            ))}
          </Stack>
          {forceable.length ? (
            <Checkbox mt="xs" label="I read what is on Google now; post anyway" checked={force} onChange={(e) => setForce(e.currentTarget.checked)} />
          ) : null}
        </Alert>
      ) : null}
      {reply.status !== 'posting' ? (
        <Group align="flex-end">
          <Textarea label="Reason (optional)" value={reason} onChange={(e) => setReason(e.currentTarget.value)} autosize w={320} />
          <Button variant="subtle" color="orange" loading={reject.isPending} onClick={() => reject.mutate()}>
            Reject
          </Button>
        </Group>
      ) : null}
    </Stack>
  );
}
