// The Reputation workspace: the reviews list shows each review's stars,
// sentiment and reply state and opens one; a review's panel asks the agent for
// a draft (with the person's direction), has it revise the waiting reply — a
// preset, the person's words, or a new draft — following the run until it
// ends, offers the reply's earlier versions back, approves the waiting reply's
// exact text, posts it — sending `force` only when the person ticks it — and
// shows the platform's blockers in words;
// a profile connects through Google's consent screen, chooses its location and
// arms; insights say "—" where there is nothing to count.
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { Reputation } from '../src';
import { Insights } from '../src/reputation/Insights';
import { ProfilePanel } from '../src/reputation/Profiles';
import { ReviewPanel } from '../src/reputation/ReviewPanel';
import { fakePlatform, renderUi, Reply } from '../../../test/harness';

const API = '/api/v2/reputation';
const listOf = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });

function profile(overrides: Record<string, unknown> = {}) {
  return {
    id: 'pr1',
    site: 1,
    site_name: 'Demo site',
    name: 'Northwind',
    account: 'accounts/111',
    location: 'locations/222',
    choices: [{ location: 'locations/222', account: 'accounts/111', title: 'Northwind Plumbing', address: '1 Main St' }],
    snapshot: { location: 'locations/222', title: 'Northwind Plumbing', description: 'Plumbing.', hours: [], categories: [] },
    connected: true,
    connecting: false,
    connected_as: 'Northwind',
    connected_at: '2026-11-20T09:00:00Z',
    average_rating: 4.2,
    total_reviews: 12,
    unanswered: 3,
    synced_at: '2026-11-26T09:41:00Z',
    sync_complete: true,
    last_error: '',
    auto_draft: false,
    armed: false,
    reply_guidance: '',
    deployment_armed: false,
    can_manage: true,
    can_respond: true,
    created_at: '2026-11-20T09:00:00Z',
    updated_at: '2026-11-26T09:41:00Z',
    ...overrides,
  };
}

function review(overrides: Record<string, unknown> = {}) {
  return {
    id: 'rv1',
    profile: 'pr1',
    profile_name: 'Northwind Plumbing',
    rating: 2,
    comment: 'Three hours late and nobody called.',
    reviewer: 'Dana Whitfield',
    anonymous: false,
    created: '2026-11-20T10:00:00Z',
    updated: '2026-11-20T10:00:00Z',
    reply: '',
    replied: null,
    reply_state: '',
    gone: false,
    featured: false,
    analysis: { sentiment: 'negative', topics: ['punctuality'], summary: 'Late, no call.', needs_attention: true, language: 'en' },
    analyzed_at: '2026-11-20T10:05:00Z',
    analysis_run: null,
    waiting: null,
    ...overrides,
  };
}

function reply(overrides: Record<string, unknown> = {}) {
  return {
    id: 'rp1',
    review: 'rv1',
    text: 'Thank you, Dana. We are sorry for the wait.',
    status: 'draft',
    origin: 'agent',
    run: null,
    guard: [],
    approved_by: null,
    approved_at: null,
    posted_at: null,
    error: '',
    reason: '',
    blockers: [{ code: 'not_approved', message: 'a person who may respond has not approved this exact text', forceable: false }],
    created_by: null,
    created_at: '2026-11-20T10:05:00Z',
    updated_at: '2026-11-20T10:05:00Z',
    history: [],
    ...overrides,
  };
}

function run(overrides: Record<string, unknown> = {}) {
  return {
    id: 'run-1',
    agent: 'reputation',
    status: 'succeeded',
    is_final: true,
    trigger: 'rest',
    target: { type: 'review', id: 1 },
    input: {},
    output: { json: { drafted: true, revised: true, skipped: '' } },
    error: '',
    cost_usd: '0.01',
    tokens: 900,
    trace_id: 't',
    schema_version: '1',
    created_at: '2026-11-20T10:06:00Z',
    finished_at: '2026-11-20T10:06:05Z',
    links: {},
    ...overrides,
  };
}

describe('the reviews', () => {
  it('lists stars, sentiment and what needs a person, and opens a review', async () => {
    const platform = fakePlatform({
      [`GET ${API}/reviews/`]: () => listOf([review(), review({ id: 'rv2', rating: 5, comment: 'Great', analysis: null, reply: 'Thanks' })]),
      [`GET ${API}/profiles/`]: () => listOf([profile()]),
    });
    const { go } = renderUi(<Reputation siteId={1} />, { api: platform.api });
    const table = await screen.findByRole('table', { name: 'Reviews' });
    expect(within(table).getByLabelText('2 of 5 stars')).toBeInTheDocument();
    expect(within(table).getByText('Negative')).toBeInTheDocument();
    expect(within(table).getByText('needs a person')).toBeInTheDocument();
    expect(within(table).getByText('replied')).toBeInTheDocument();
    await userEvent.click(within(table).getByRole('button', { name: /Three hours late/ }));
    expect(go).toHaveBeenCalledWith({ to: 'reputation-review', id: 'rv1' });
    const asked = platform.calls.find((c) => c.path === `${API}/reviews/`);
    expect(asked?.query.get('site')).toBe('1');
    expect(asked?.query.get('gone')).toBe('false');
  });
});

describe('a review', () => {
  it('asks the agent for a draft when nothing waits, with what the person wants it to know', async () => {
    let asked: unknown;
    const platform = fakePlatform({
      [`GET ${API}/reviews/rv1/`]: () => review(),
      [`GET ${API}/replies/`]: () => listOf([]),
      [`POST ${API}/reviews/rv1/ask/`]: ({ body }) => {
        asked = body;
        return new Reply(202, { runs: ['run-1'] });
      },
      ['GET /api/v2/agent-runs/run-1/']: () => run({ status: 'running', is_final: false, finished_at: null }),
    });
    renderUi(<ReviewPanel reviewId="rv1" />, { api: platform.api });
    expect(await screen.findByText('Late, no call.')).toBeInTheDocument();
    await userEvent.type(screen.getByRole('textbox', { name: /Anything the agent should know/ }), 'Mention the new dispatch line.');
    await userEvent.click(screen.getByRole('button', { name: 'Draft a reply with AI' }));
    await waitFor(() => expect(asked).toEqual({ draft: true, instruction: 'Mention the new dispatch line.' }));
    expect(await screen.findByText(/The reputation agent is on it/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Draft a reply with AI' })).toBeDisabled(); // one run at a time
  });

  it('has the agent revise the waiting reply — a preset, the person’s words, or a new one — and follows the run', async () => {
    const revised: unknown[] = [];
    let final = false;
    const platform = fakePlatform({
      [`GET ${API}/reviews/rv1/`]: () => review({ waiting: { id: 'rp1', status: 'draft' } }),
      [`GET ${API}/replies/`]: () => listOf([reply()]),
      [`POST ${API}/replies/rp1/revise/`]: ({ body }) => {
        revised.push(body);
        return new Reply(202, { runs: [`run-${revised.length}`] });
      },
      ['GET /api/v2/agent-runs/run-1/']: () =>
        final
          ? run({ output: { json: { drafted: false, revised: false, skipped: 'the reply changed after the revision was asked for; its newer text is kept' } } })
          : run({ status: 'running', is_final: false, finished_at: null }),
      ['GET /api/v2/agent-runs/run-2/']: () => run({ id: 'run-2' }),
      ['GET /api/v2/agent-runs/run-3/']: () => run({ id: 'run-3' }),
    });
    renderUi(<ReviewPanel reviewId="rv1" />, { api: platform.api });
    await userEvent.click(await screen.findByRole('button', { name: 'Shorter' }));
    await waitFor(() => expect(revised).toEqual([{ instruction: 'Make it shorter.', fresh: false }]));
    expect(await screen.findByText('The reputation agent is revising the draft…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Warmer' })).toBeDisabled(); // one run at a time
    expect(screen.getByRole('textbox', { name: 'The reply' })).toBeDisabled(); // typing now would be overwritten
    expect(screen.getByRole('button', { name: 'Approve this text' })).toBeDisabled();
    final = true;
    expect(await screen.findByText(/Nothing was changed: the reply changed after/, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'The reply' })).toBeEnabled();

    expect(screen.getByRole('button', { name: 'Revise with AI' })).toBeDisabled(); // nothing said yet
    await userEvent.type(screen.getByRole('textbox', { name: 'What should the agent change?' }), 'Mention the follow-up visit.');
    await userEvent.click(screen.getByRole('button', { name: 'Revise with AI' }));
    await waitFor(() => expect(revised).toHaveLength(2));
    expect(revised[1]).toEqual({ instruction: 'Mention the follow-up visit.', fresh: false });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Write a new one with AI' })).toBeEnabled());
    await userEvent.click(screen.getByRole('button', { name: 'Write a new one with AI' }));
    await waitFor(() => expect(revised[2]).toEqual({ instruction: '', fresh: true }));
  });

  it('says in words when the platform has no model to revise with, and gives the editor back', async () => {
    const platform = fakePlatform({
      [`GET ${API}/reviews/rv1/`]: () => review({ waiting: { id: 'rp1', status: 'draft' } }),
      [`GET ${API}/replies/`]: () => listOf([reply()]),
      [`POST ${API}/replies/rp1/revise/`]: () => new Reply(202, { runs: ['run-1'] }),
      ['GET /api/v2/agent-runs/run-1/']: () =>
        run({ status: 'failed', output: {}, error: 'no recording at /recordings/reputation/review-R1-revise/00.json: record this step' }),
    });
    renderUi(<ReviewPanel reviewId="rv1" />, { api: platform.api });
    await userEvent.click(await screen.findByRole('button', { name: 'Shorter' }));
    expect(await screen.findByText(/This platform has no AI model connected/)).toBeInTheDocument();
    expect(screen.getByText(/no recording at/)).toBeInTheDocument(); // the platform's own words, beneath
    expect(screen.getByRole('textbox', { name: 'The reply' })).toBeEnabled();
  });

  it('saves the person’s unsaved edit before the agent revises it, and offers earlier versions back', async () => {
    const order: string[] = [];
    const earlier = 'Thank you, Dana. We are very sorry we kept you waiting three hours.';
    const history = [{ text: earlier, at: '2026-11-20T10:06:00Z', by: 'agent', instruction: 'Make it shorter.' }];
    const platform = fakePlatform({
      [`GET ${API}/reviews/rv1/`]: () => review({ waiting: { id: 'rp1', status: 'draft' } }),
      [`GET ${API}/replies/`]: () => listOf([reply({ history })]),
      [`PATCH ${API}/replies/rp1/`]: ({ body }) => {
        order.push(`save:${(body as { text: string }).text}`);
        return reply(body as Record<string, unknown>);
      },
      [`POST ${API}/replies/rp1/revise/`]: () => {
        order.push('revise');
        return new Reply(202, { runs: ['run-1'] });
      },
      ['GET /api/v2/agent-runs/run-1/']: () => run({ status: 'running', is_final: false, finished_at: null }),
    });
    renderUi(<ReviewPanel reviewId="rv1" />, { api: platform.api });
    await userEvent.click(await screen.findByRole('button', { name: 'Show earlier versions (1)' }));
    expect(screen.getByText(/Before the agent’s revision — asked: “Make it shorter.”/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Use this text' }));
    expect(screen.getByRole('textbox', { name: 'The reply' })).toHaveValue(earlier);
    await userEvent.click(screen.getByRole('button', { name: 'More formal' }));
    await waitFor(() => expect(order).toEqual([`save:${earlier}`, 'revise']));
  });

  it('approves the exact text, then posts — forcing only what a person ticked', async () => {
    let status = 'draft';
    const posted: unknown[] = [];
    const blockers = () =>
      status === 'draft'
        ? [{ code: 'not_approved', message: 'a person who may respond has not approved this exact text', forceable: false }]
        : [{ code: 'changed_since', message: 'someone replied to this review on Google after the draft was made', forceable: true }];
    const platform = fakePlatform({
      [`GET ${API}/reviews/rv1/`]: () => review({ waiting: { id: 'rp1', status } }),
      [`GET ${API}/replies/`]: () => listOf([reply({ status, blockers: blockers(), updated_at: status })]),
      [`POST ${API}/replies/rp1/approve/`]: () => {
        status = 'approved';
        return reply({ status });
      },
      [`POST ${API}/replies/rp1/post/`]: ({ body }) => {
        posted.push(body);
        status = 'posting';
        return new Reply(202, reply({ status, blockers: [] }));
      },
    });
    renderUi(<ReviewPanel reviewId="rv1" />, { api: platform.api });
    expect(await screen.findByText(/has not approved this exact text/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Approve this text' }));
    const post = await screen.findByRole('button', { name: 'Post to Google' });
    expect(post).toBeDisabled(); // held by a gate a person has not lifted
    await userEvent.click(screen.getByRole('checkbox', { name: /post anyway/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Post to Google' }));
    await waitFor(() => expect(posted).toEqual([{ force: true }]));
  });
});

describe('a profile', () => {
  it('connects through Google’s consent screen and says what the deployment has not armed', async () => {
    const platform = fakePlatform({
      [`GET ${API}/profiles/pr1/`]: () => profile({ connected: false, location: '', choices: [], snapshot: null }),
      [`POST ${API}/profiles/pr1/connect/`]: () => ({ url: 'https://accounts.google.com/o/oauth2/v2/auth?state=s' }),
      [`GET ${API}/profiles/pr1/public-file/`]: () => ({ path: '_data/reviews.yml', content: 'reviews: []\n' }),
      [`GET ${API}/edits/`]: () => listOf([]),
    });
    renderUi(<ProfilePanel profileId="pr1" />, { api: platform.api });
    await userEvent.click(await screen.findByRole('button', { name: 'Connect with Google' }));
    expect(await screen.findByRole('link', { name: 'Continue to Google' })).toHaveAttribute('href', 'https://accounts.google.com/o/oauth2/v2/auth?state=s');
    expect(screen.getByText(/ZER0_GBP_PUBLISH/)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: /Armed/ })).toBeDisabled();
    expect(screen.getByRole('link', { name: 'Download reviews.yml' })).toHaveAttribute('download', 'reviews.yml');
  });

  it('arms a connected profile and saves its guidance', async () => {
    const patches: unknown[] = [];
    const platform = fakePlatform({
      [`GET ${API}/profiles/pr1/`]: () => profile(),
      [`PATCH ${API}/profiles/pr1/`]: ({ body }) => {
        patches.push(body);
        return profile(body as Record<string, unknown>);
      },
      [`GET ${API}/profiles/pr1/public-file/`]: () => ({ path: '_data/reviews.yml', content: '' }),
      [`GET ${API}/edits/`]: () => listOf([]),
    });
    renderUi(<ProfilePanel profileId="pr1" />, { api: platform.api });
    await userEvent.click(await screen.findByRole('switch', { name: /Armed/ }));
    await userEvent.type(screen.getByRole('textbox', { name: /Guidance for every reply/ }), 'Sign off as the team.');
    await userEvent.click(screen.getByRole('button', { name: 'Save guidance' }));
    await waitFor(() => expect(patches).toEqual([{ armed: true }, { reply_guidance: 'Sign off as the team.' }]));
  });
});

describe('insights', () => {
  it('shows — where there is nothing to count', async () => {
    const platform = fakePlatform({
      [`GET ${API}/profiles/`]: () => listOf([profile()]),
      [`GET ${API}/insights/`]: () => ({
        count: 2,
        average: 3.5,
        distribution: { '1': 0, '2': 1, '3': 0, '4': 0, '5': 1 },
        replied: 0,
        response_rate: 0,
        median_reply_hours: null,
        unanswered: 2,
        unanswered_negative: 1,
        oldest_unanswered_days: 6,
        by_month: [{ month: '2026-11', count: 2, average: 3.5 }],
        analysed: 0,
        sentiment: { positive: 0, neutral: 0, mixed: 0, negative: 0 },
        needs_attention: 0,
        topics: [],
        keywords: [{ word: 'late', count: 2 }],
      }),
    });
    renderUi(<Insights siteId={1} />, { api: platform.api });
    expect((await screen.findByText('Average rating')).nextSibling).toHaveTextContent('3.5');
    expect(screen.getByText('Median time to reply').nextSibling).toHaveTextContent('—');
    expect(screen.getByText(/The agent has read none of these reviews yet/)).toBeInTheDocument();
    expect(screen.getByText('late · 2')).toBeInTheDocument();
  });
});
