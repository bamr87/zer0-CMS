// The studio's routes: each area's path, the editor and the run timeline
// under them, and an empty state for each area a later milestone builds.
// The workspaces themselves are @zer0/ui's; this file only places them, and
// turns the destinations they ask for (Destination) into paths.
import { Alert, Anchor, Button, Group, Stack, Text, Title } from '@mantine/core';
import type { ApiClient } from '@zer0/api';
import {
  AccountWorkspace,
  AieoWorkspace,
  BookShelf,
  ContentSwitches,
  BookView,
  ChapterWriter,
  ClaimCheckView,
  Distribution,
  IdeasWorkspace,
  JobLog,
  Newsroom,
  OutboxDesk,
  Overview,
  PageEditor,
  PageList,
  Reputation,
  ResearchWorkspace,
  shortId,
  SitesWorkspace,
  SiteView,
  SourceView,
  StudioProvider,
  SuggestionInbox,
  TrialView,
  type AccountSection,
  type AieoSection,
  type AuthHost,
  type Destination,
  type OpenStream,
  type OutboxTab,
} from '@zer0/ui';
import { useCallback, useRef, type ReactNode } from 'react';
import { Link, Navigate, Route, Routes, useNavigate, useParams, useSearchParams } from 'react-router';

import { AiArea } from './ai/AiArea';
import { CreateArea } from './ai/CreateArea';
import { AREAS, type Area } from './areas';
import { browserAuth, SignedIn } from './auth';
import { Shell } from './Shell';
import { SiteProvider, useSite } from './site';

export function pathFor(to: Destination): string {
  switch (to.to) {
    case 'page':
      return to.tab ? `/write/${to.id}?tab=${to.tab}` : `/write/${to.id}`;
    case 'pages':
      return '/write';
    case 'create':
      return '/create';
    case 'run':
      return `/ai/runs/${to.id}`;
    case 'review':
      return to.runId ? `/review?run=${to.runId}` : '/review';
    case 'ai':
      return to.section && to.section !== 'runs' ? `/ai/${to.section}` : '/ai';
    case 'assistant':
      return `/ai/assistants/${to.id ?? 'new'}`;
    case 'pipeline':
      return `/ai/pipelines/${to.id ?? 'new'}`;
    case 'schema':
      return `/ai/schemas/${to.id ?? 'new'}`;
    case 'conversation':
      return `/ai/conversations/${to.id}`;
    case 'brief':
      return `/create/briefs/${to.id ?? 'new'}`;
    case 'briefs':
      return '/create/briefs';
    case 'ideas':
      return '/ideas';
    case 'research':
      return '/research';
    case 'source':
      return `/research/sources/${to.id}`;
    case 'newsroom':
      return '/newsroom';
    case 'story':
      return `/newsroom/stories/${to.id}`;
    case 'books':
      return '/books';
    case 'book':
      return `/books/${to.id}`;
    case 'chapter':
      return `/books/${to.book}/chapters/${to.id}`;
    case 'outbox':
      return to.tab && to.tab !== 'belt' ? `/outbox/${to.tab}` : '/outbox';
    case 'trial':
      return `/outbox/trials/${to.id}`;
    case 'claim-check':
      return `/outbox/claims/${to.id}`;
    case 'sites':
      return '/sites';
    case 'site':
      return `/sites/${to.id}`;
    case 'job':
      return `/sites/jobs/${to.id}`;
    case 'distribution':
      return to.tab && to.tab !== 'queue' ? `/distribution?tab=${to.tab}` : '/distribution';
    case 'distribution-post':
      return `/distribution/posts/${to.id}`;
    case 'channel':
      return `/distribution/channels/${to.id}`;
    case 'reputation':
      return to.tab && to.tab !== 'reviews' ? `/reputation?tab=${to.tab}` : '/reputation';
    case 'reputation-review':
      return `/reputation/reviews/${to.id}`;
    case 'reputation-profile':
      return `/reputation/profiles/${to.id}`;
    case 'automation':
      return `/ai/automations/${to.id ?? 'new'}`;
    case 'aieo':
      return to.section && to.section !== 'audit' ? `/sites/aieo/${to.section}` : '/sites/aieo';
    case 'switches':
      return '/sites/switches';
    case 'account':
      return to.section && to.section !== 'security' ? `/account/${to.section}` : '/account';
  }
}

/** Asked before the studio navigates away from an editor holding unsaved edits. */
export const LEAVE_UNSAVED = 'You have unsaved edits on this page. Leave and discard them?';

export function App({ api, stream, auth = browserAuth, leave }: { api: ApiClient; stream: OpenStream; auth?: AuthHost; leave?: (url: string) => void }) {
  const navigate = useNavigate();
  // An editor reports unsaved edits here (Host.setDirty); every in-app move asks first while they exist.
  const dirty = useRef(false);
  const setDirty = useCallback((value: boolean) => {
    dirty.current = value;
  }, []);
  const mayLeave = useCallback(() => !dirty.current || window.confirm(LEAVE_UNSAVED), []);
  const go = useCallback(
    (to: Destination) => {
      if (mayLeave()) void navigate(pathFor(to));
    },
    [navigate, mayLeave],
  );
  return (
    <StudioProvider api={api} stream={stream} go={go} auth={auth} setDirty={setDirty}>
      <SignedIn leave={leave}>
        {(person) => (
          <SiteProvider>
            <Routes>
              <Route element={<Shell person={person} mayLeave={mayLeave} />}>
                <Route index element={<Home />} />
                <Route path="write" element={<Write />} />
                <Route path="write/:id" element={<EditPage />} />
                <Route path="create/*" element={<CreateArea />} />
                <Route path="review" element={<Review />} />
                <Route path="ai/*" element={<AiArea />} />
                <Route path="ideas" element={<Ideas />} />
                <Route path="research" element={<Research />} />
                <Route path="research/sources/:id" element={<SourcePage />} />
                <Route path="newsroom" element={<NewsroomArea />} />
                <Route path="newsroom/stories/:id" element={<NewsroomArea />} />
                <Route path="books" element={<Books />} />
                <Route path="books/:id" element={<BookPage />} />
                <Route path="books/:book/chapters/:id" element={<ChapterPage />} />
                <Route path="outbox" element={<Outbox />} />
                <Route path="outbox/:tab" element={<Outbox />} />
                <Route path="outbox/trials/:id" element={<TrialPage />} />
                <Route path="outbox/claims/:id" element={<ClaimCheckPage />} />
                <Route path="sites" element={<Sites />} />
                <Route path="sites/jobs/:id" element={<JobPage />} />
                <Route path="sites/:id" element={<SitePage />} />
                <Route path="distribution" element={<DistributionArea />} />
                <Route path="distribution/posts/:post" element={<DistributionArea />} />
                <Route path="distribution/channels/:channel" element={<DistributionArea />} />
                <Route path="reputation" element={<ReputationArea />} />
                <Route path="reputation/reviews/:review" element={<ReputationArea />} />
                <Route path="reputation/profiles/:profile" element={<ReputationArea />} />
                <Route path="sites/aieo/:section?" element={<Aieo />} />
                <Route path="sites/switches" element={<Switches />} />
                <Route path="account/provider/callback" element={<ProviderReturn />} />
                <Route path="account/:section?" element={<Account />} />
                {AREAS.filter((area) => area.milestone).map((area) => (
                  <Route key={area.path} path={area.path.slice(1)} element={<Planned area={area} />} />
                ))}
                <Route path="*" element={<Section title="Not found">There is nothing at this address.</Section>} />
              </Route>
            </Routes>
          </SiteProvider>
        )}
      </SignedIn>
    </StudioProvider>
  );
}

const ACCOUNT_SECTIONS: readonly AccountSection[] = ['security', 'sessions', 'tokens'];

function Account() {
  const { section } = useParams();
  const navigate = useNavigate();
  const known = ACCOUNT_SECTIONS.find((s) => s === section);
  if (section && !known) return <Section title="Not found">There is nothing at this address.</Section>;
  return (
    <Section title="Your account">
      <AccountWorkspace section={known ?? 'security'} onSection={(next) => void navigate(pathFor({ to: 'account', section: next }))} />
    </Section>
  );
}

/** Back from an IdP or GitHub while signed in: a provider just connected, or what went wrong. */
function ProviderReturn() {
  const [params] = useSearchParams();
  const error = params.get('error');
  if (!error) return <Navigate to="/account" replace />;
  return (
    <Section title="Your account">
      <Alert color="red">Connecting the provider did not finish ({error}).</Alert>
      <Anchor component={Link} to="/account">
        Back to your account
      </Anchor>
    </Section>
  );
}

function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>{title}</Title>
        {action}
      </Group>
      {children}
    </Stack>
  );
}

function Home() {
  const { siteId } = useSite();
  return (
    <Section title="Home">
      <Overview siteId={siteId} />
    </Section>
  );
}

function Write() {
  const { siteId } = useSite();
  const navigate = useNavigate();
  return (
    <Section title="Write" action={<Button onClick={() => void navigate('/create')}>New page</Button>}>
      <PageList siteId={siteId} />
    </Section>
  );
}

function EditPage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  return <PageEditor key={id} pageId={Number(id)} tab={params.get('tab') === 'suggestions' ? 'suggestions' : undefined} />;
}

function Review() {
  const { siteId } = useSite();
  const [params] = useSearchParams();
  const runId = params.get('run') || undefined;
  return (
    <Section title={runId ? `Review run ${shortId(runId)}` : 'Review'}>
      <SuggestionInbox siteId={runId ? undefined : siteId} runId={runId} />
    </Section>
  );
}

function Ideas() {
  const { siteId } = useSite();
  return (
    <Section title="Ideas">
      <IdeasWorkspace siteId={siteId} />
    </Section>
  );
}

/** Opens the studio's Research area on the page a person is reading, to capture it there. */
export const bookmarkletFor = (origin: string) =>
  `javascript:void(open('${origin}/studio/research?url='+encodeURIComponent(location.href)))`;

function Research() {
  const { siteId } = useSite();
  const [params] = useSearchParams();
  return (
    <Section title="Research">
      <ResearchWorkspace siteId={siteId} captureUrl={params.get('url') ?? undefined} bookmarklet={bookmarkletFor(window.location.origin)} />
    </Section>
  );
}

function SourcePage() {
  const { id = '' } = useParams();
  return <SourceView key={id} sourceId={id} />;
}

function NewsroomArea() {
  const { siteId } = useSite();
  const { id } = useParams();
  return (
    <Section title="Newsroom">
      <Newsroom siteId={siteId} storyId={id} />
    </Section>
  );
}

function Books() {
  return (
    <Section title="Books">
      <BookShelf />
    </Section>
  );
}

function BookPage() {
  const { id } = useParams();
  return <BookView key={id} bookId={Number(id)} />;
}

function ChapterPage() {
  const { book, id } = useParams();
  return <ChapterWriter key={id} bookId={Number(book)} chapterId={Number(id)} />;
}

const OUTBOX_TABS: readonly string[] = ['belt', 'trials', 'claims'];

function Outbox() {
  const { tab } = useParams();
  return (
    <Section title="Outbox">
      <OutboxDesk tab={tab && OUTBOX_TABS.includes(tab) ? (tab as OutboxTab) : 'belt'} />
    </Section>
  );
}

function TrialPage() {
  const { id = '' } = useParams();
  return <TrialView key={id} trialId={id} />;
}

function ClaimCheckPage() {
  const { id = '' } = useParams();
  return <ClaimCheckView key={id} checkId={id} />;
}

function Sites() {
  return (
    <Section title="Sites">
      <SitesWorkspace />
    </Section>
  );
}

function SitePage() {
  const { id } = useParams();
  return <SiteView key={id} siteId={Number(id)} />;
}

function JobPage() {
  const { id = '' } = useParams();
  return <JobLog key={id} jobId={id} />;
}

const DISTRIBUTION_TABS = ['queue', 'channels', 'ledger', 'statistics'] as const;

function DistributionArea() {
  const { siteId } = useSite();
  const { post, channel } = useParams();
  const [params] = useSearchParams();
  const tab = DISTRIBUTION_TABS.find((t) => t === params.get('tab'));
  return (
    <Section title="Distribution">
      <Distribution siteId={siteId} tab={tab} postId={post} channelId={channel} connecting={params.get('connecting') === '1'} />
    </Section>
  );
}

const REPUTATION_TABS = ['reviews', 'insights', 'profiles'] as const;

function ReputationArea() {
  const { siteId } = useSite();
  const { review, profile } = useParams();
  const [params] = useSearchParams();
  const tab = REPUTATION_TABS.find((t) => t === params.get('tab'));
  return (
    <Section title="Reputation">
      <Reputation siteId={siteId} tab={tab} reviewId={review} profileId={profile} connecting={params.get('connecting') === '1'} />
    </Section>
  );
}

function Aieo() {
  const { siteId } = useSite();
  const { section } = useParams();
  return (
    <Section title="AIEO">
      <AieoWorkspace siteId={siteId} section={(section as AieoSection | undefined) ?? 'audit'} />
    </Section>
  );
}

function Switches() {
  return (
    <Section title="Content switches">
      <ContentSwitches />
    </Section>
  );
}

function Planned({ area }: { area: Area }) {
  return (
    <Section title={area.label}>
      <Text>{area.summary}</Text>
      <Alert color="gray" title="Not built yet">
        This area arrives with PLAN {area.milestone} (docs/plan/PLAN.md § 3). Everything it shows will also reach the VS Code
        extension.
      </Alert>
    </Section>
  );
}
