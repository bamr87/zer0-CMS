// A review's panel: what the customer wrote (their words, shown as text), the
// business's reply on Google, the reputation agent's reading of it, and the
// reply waiting for it — drafted by a person or the agent, checked by the
// brand guard, approved by someone who may respond, then posted by the worker
// through every gate again (each blocker said in words; a person may lift the
// ones `forceable` marks, never approval or the switches). A person steers the
// agent in words: a direction for its first draft, and for the reply that
// waits, a preset or their own instruction to revise it, or a new draft in its
// place — the run followed until it ends, the text it replaced kept among the
// reply's earlier versions. Choosing the review for the site's reviews file is
// here too.
import { Alert, Badge, Button, Checkbox, Group, Loader, Paper, Stack, Switch, Text, Textarea, TextInput, Title } from '@mantine/core';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import type { ReputationReply, ReputationReview } from '@zer0/api';
import { type ReactNode, useEffect, useState } from 'react';

import { call, errorText } from '../call';
import { useApi } from '../context';
import { field, useRun } from '../research/runs';
import { day, replyStatus, sentimentOf, stars, starsLabel, useReplies, useReview, when } from './shared';

const REPLY_MAX_BYTES = 4096;
const INSTRUCTION_MAX = 500; // reputation/services.py INSTRUCTION_MAX
const bytes = (text: string) => new TextEncoder().encode(text).length;

/** One-click directions for the agent; each is sent as the person's instruction, in these words. */
export const PRESETS: { label: string; instruction: string }[] = [
  { label: 'Shorter', instruction: 'Make it shorter.' },
  { label: 'Warmer', instruction: 'Make it warmer and more personal.' },
  { label: 'More formal', instruction: 'Make it more formal.' },
  { label: 'More specific', instruction: 'Answer more specifically to what the reviewer said.' },
];

/** What the agent was asked to do, so the panel can say what it is doing. */
interface Asked {
  run: string;
  working: string;
}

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
  // The agent runs on the worker: the panel follows its run, and reads the review again when it ends.
  const [asked, setAsked] = useState<Asked | null>(null);
  const [direction, setDirection] = useState('');
  const ask = useMutation({
    mutationFn: (draft: boolean) => {
      const instruction = draft ? direction.trim() : '';
      return call(api.POST('/api/v2/reputation/reviews/{public_id}/ask/', { ...path, body: { draft, instruction } }));
    },
    onSuccess: (data, draft) => {
      setDirection('');
      const id = data.runs[0];
      if (!id) return;
      setAsked({
        run: id,
        working: draft
          ? 'The reputation agent is on it; its reading and draft appear here when it finishes.'
          : 'The reputation agent is on it; its reading appears here when it finishes.',
      });
    },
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
  const run = useRun(asked?.run ?? null);
  const final = run.data?.is_final ?? false;
  const working = asked !== null && !final && !run.isError;
  useEffect(() => {
    if (final) void qc.invalidateQueries({ queryKey: ['reputation'] });
  }, [final, qc]);
  // Said beside the buttons that asked for it, not at the foot of the panel where it scrolls out of sight.
  const agent = asked ? <AgentStatus asked={asked} run={run} /> : null;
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
      {waiting ? <ReplyEditor key={waiting.updated_at} reply={waiting} busy={working} onAsked={setAsked} agent={agent} /> : null}
      {!waiting && !review.gone && !composing ? (
        <Group>
          <Button variant="default" onClick={() => setComposing(true)}>
            Write a new reply
          </Button>
        </Group>
      ) : null}
      {!waiting && !review.gone && composing ? (
        <Stack gap="xs">
          <TextInput
            label="Anything the agent should know? (optional)"
            description="It drafts with this in mind, inside the profile’s guidance — say what to mention, or how to sound."
            maxLength={INSTRUCTION_MAX}
            value={direction}
            onChange={(e) => setDirection(e.currentTarget.value)}
          />
          <Group>
            <Button loading={ask.isPending} disabled={working} onClick={() => ask.mutate(true)}>
              Draft a reply with AI
            </Button>
            <Button variant="default" loading={ask.isPending} disabled={working} onClick={() => ask.mutate(false)}>
              Read it with AI
            </Button>
          </Group>
          {agent}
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
      {!waiting && !(!review.gone && composing) ? agent : null}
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

function ReplyEditor({
  reply,
  busy,
  onAsked,
  agent,
}: {
  reply: ReputationReply;
  busy: boolean;
  onAsked: (asked: Asked) => void;
  agent: ReactNode;
}) {
  const api = useApi();
  const qc = useQueryClient();
  const [text, setText] = useState(reply.text);
  const [force, setForce] = useState(false);
  const [reason, setReason] = useState('');
  const [direction, setDirection] = useState('');
  const [earlier, setEarlier] = useState(false);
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
  const changed = text !== reply.text;
  // The agent revises the text the person sees: an unsaved edit is saved first, so it is what the agent rewrites.
  const revise = useMutation({
    mutationFn: async ({ instruction, fresh }: { instruction: string; fresh: boolean }) => {
      if (changed) await call(api.PATCH('/api/v2/reputation/replies/{public_id}/', { ...path, body: { text } }));
      return call(api.POST('/api/v2/reputation/replies/{public_id}/revise/', { ...path, body: { instruction, fresh } }));
    },
    onSuccess: (data, { fresh }) => {
      setDirection('');
      const id = data.runs[0];
      if (!id) return;
      onAsked({
        run: id,
        working: fresh ? 'The reputation agent is writing a new draft…' : 'The reputation agent is revising the draft…',
      });
    },
  });
  const status = replyStatus(reply.status);
  const errors = reply.guard.filter((f) => f.level === 'error');
  const forceable = reply.blockers.filter((b) => b.forceable);
  const held = reply.blockers.filter((b) => !b.forceable || !force);
  const failure = save.error ?? approve.error ?? reject.error ?? post.error ?? revise.error;
  const editable = reply.status !== 'posting';
  const asking = busy || revise.isPending;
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
        // While the agent rewrites the reply, typing here would be overwritten when its text lands: hold the editor.
        disabled={reply.status === 'posting' || busy}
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
        <Button variant="default" disabled={!changed || busy} loading={save.isPending} onClick={() => save.mutate()}>
          Save
        </Button>
        {reply.status === 'draft' || reply.status === 'failed' ? (
          <Button disabled={changed || errors.length > 0 || busy} loading={approve.isPending} onClick={() => approve.mutate()}>
            Approve this text
          </Button>
        ) : null}
        {reply.status === 'approved' || reply.status === 'failed' ? (
          <Button color="green" disabled={changed || held.length > 0 || busy} loading={post.isPending} onClick={() => post.mutate()}>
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
      {editable ? (
        <Stack gap={6}>
          <Text size="sm" fw={500}>
            Change it with AI
          </Text>
          <Group gap="xs">
            {PRESETS.map((p) => (
              <Button key={p.label} size="xs" variant="light" disabled={asking} onClick={() => revise.mutate({ instruction: p.instruction, fresh: false })}>
                {p.label}
              </Button>
            ))}
          </Group>
          <Textarea
            aria-label="What should the agent change?"
            placeholder="Or say it in your words: mention the follow-up session, drop the second sentence, answer in Spanish…"
            description="The agent rewrites the draft, inside the profile’s guidance. Approval is of the exact text, so a revised reply needs approving again."
            maxLength={INSTRUCTION_MAX}
            autosize
            minRows={1}
            value={direction}
            onChange={(e) => setDirection(e.currentTarget.value)}
          />
          <Group>
            <Button variant="light" disabled={asking || !direction.trim()} loading={revise.isPending} onClick={() => revise.mutate({ instruction: direction.trim(), fresh: false })}>
              Revise with AI
            </Button>
            <Button variant="default" disabled={asking} loading={revise.isPending} onClick={() => revise.mutate({ instruction: direction.trim(), fresh: true })}>
              Write a new one with AI
            </Button>
          </Group>
          {agent}
        </Stack>
      ) : null}
      {reply.history.length ? (
        <Stack gap={4}>
          <Button variant="subtle" size="xs" w="fit-content" onClick={() => setEarlier((open) => !open)}>
            {earlier ? 'Hide' : 'Show'} earlier versions ({reply.history.length})
          </Button>
          {earlier
            ? reply.history.map((v, i) => (
                <Paper key={`${v.at}-${i}`} withBorder p="xs">
                  <Text size="xs" c="dimmed">
                    {replacedBy(v)} · {when(v.at)}
                  </Text>
                  <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
                    {v.text}
                  </Text>
                  {editable ? (
                    <Button size="xs" variant="subtle" disabled={busy} onClick={() => setText(v.text)}>
                      Use this text
                    </Button>
                  ) : null}
                </Paper>
              ))
            : null}
        </Stack>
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

/** Who replaced an earlier version of a reply, and what they asked the agent for. */
function replacedBy(version: ReputationReply['history'][number]): string {
  if (version.by !== 'agent') return 'Before a person’s edit';
  return version.instruction ? `Before the agent’s revision — asked: “${version.instruction}”` : 'Before the agent’s new draft';
}

/** The agent's run, in words: working, failed with its reason, or done without changing anything and why. */
function AgentStatus({ asked, run }: { asked: Asked; run: ReturnType<typeof useRun> }) {
  if (run.isError) return <Alert color="red">{errorText(run.error)}</Alert>;
  if (!run.data?.is_final) {
    return (
      <Group gap="xs">
        <Loader size="xs" />
        <Text size="sm" c="dimmed">
          {asked.working}
        </Text>
      </Group>
    );
  }
  if (run.data.status !== 'succeeded') {
    // A platform that replays recorded answers (LLM_BACKEND=recorded) has none for a new review or a person's own
    // direction: say so in words, with the platform's own message beneath (ai/providers/recorded.py RecordingMissing).
    const unrecorded = run.data.error.startsWith('no recording at');
    return (
      <Alert color="red" title="The agent could not finish">
        {unrecorded ? (
          <Text size="sm">
            This platform has no AI model connected: it only replays answers recorded earlier, and has none for this. Whoever runs the platform sets a model
            provider (LLM_BACKEND and its key) to draft and revise with AI; until then, edit the reply by hand.
          </Text>
        ) : null}
        <Text size={unrecorded ? 'xs' : 'sm'} c={unrecorded ? 'dimmed' : undefined} mt={unrecorded ? 4 : 0}>
          {run.data.error || `The run ended ${run.data.status}.`}
        </Text>
      </Alert>
    );
  }
  const skipped = field(field(run.data.output, 'json'), 'skipped');
  return typeof skipped === 'string' && skipped ? <Alert color="yellow">Nothing was changed: {skipped}.</Alert> : null;
}
