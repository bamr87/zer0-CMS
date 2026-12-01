// Profiles: each site's Google Business Profile — whether it is connected,
// armed by a person and armed for Google by the deployment, and when it last
// synced. A profile's panel connects it through Google's consent screen,
// chooses the location the connection manages, sets the two switches (auto
// draft: the agent reads each new review and drafts a reply; armed: replies and
// edits may go to Google), the business's guidance for every reply, syncs now,
// has the agent read what it has not, shows the public profile as Google last
// showed it, proposes an edit of its description, website or phone (approved,
// then applied through every gate), and downloads the site's reviews file.
import {
  Alert,
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  Loader,
  Modal,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Title,
} from '@mantine/core';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReputationEdit, ReputationProfile } from '@zer0/api';
import { useState } from 'react';

import { call, errorText } from '../call';
import { useApi, useGo } from '../context';
import { EDITABLE, editStatus, useProfile, useProfiles, when } from './shared';

function stateOf(p: ReputationProfile): { label: string; color: string } {
  if (p.connecting) return { label: 'connecting…', color: 'blue' };
  if (!p.connected) return { label: 'not connected', color: 'gray' };
  if (!p.location) return { label: 'choose a location', color: 'yellow' };
  if (p.armed && p.deployment_armed) return { label: 'replies can go', color: 'green' };
  return { label: 'connected, not armed', color: 'yellow' };
}

export function Profiles({ siteId }: { siteId?: number }) {
  const go = useGo();
  const profiles = useProfiles(siteId);
  const [adding, setAdding] = useState(false);
  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm" c="dimmed">
          One profile per Google location; the platform reads each connected one every hour.
        </Text>
        <Button onClick={() => setAdding(true)}>Set up a profile</Button>
      </Group>
      {profiles.isPending ? <Loader /> : null}
      {profiles.isError ? <Alert color="red">{errorText(profiles.error)}</Alert> : null}
      {profiles.isSuccess && profiles.data.results.length === 0 ? (
        <Text c="dimmed">No profile yet. Set one up for a site, then connect it with the Google account that manages the business.</Text>
      ) : null}
      {profiles.isSuccess && profiles.data.results.length > 0 ? (
        <Table aria-label="Profiles">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Profile</Table.Th>
              <Table.Th>Site</Table.Th>
              <Table.Th>State</Table.Th>
              <Table.Th>Rating</Table.Th>
              <Table.Th>Not replied to</Table.Th>
              <Table.Th>Synced</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {profiles.data.results.map((p) => (
              <Table.Tr key={p.id}>
                <Table.Td>
                  <Anchor component="button" type="button" onClick={() => go({ to: 'reputation-profile', id: p.id })}>
                    {p.name}
                  </Anchor>
                </Table.Td>
                <Table.Td>{p.site_name}</Table.Td>
                <Table.Td>
                  <Badge color={stateOf(p).color}>{stateOf(p).label}</Badge>
                </Table.Td>
                <Table.Td>{p.average_rating != null ? `${p.average_rating.toFixed(1)} (${p.total_reviews})` : '—'}</Table.Td>
                <Table.Td>{p.unanswered}</Table.Td>
                <Table.Td>{when(p.synced_at)}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      ) : null}
      <Modal opened={adding} onClose={() => setAdding(false)} title="Set up a profile" closeButtonProps={{ 'aria-label': 'Close' }}>
        <NewProfile
          onDone={(id) => {
            setAdding(false);
            go({ to: 'reputation-profile', id });
          }}
        />
      </Modal>
    </Stack>
  );
}

function NewProfile({ onDone }: { onDone: (id: string) => void }) {
  const api = useApi();
  const qc = useQueryClient();
  const sites = useQuery({ queryKey: ['sites'], queryFn: () => call(api.GET('/api/v2/sites/')) });
  const [site, setSite] = useState<string | null>(null);
  const [name, setName] = useState('');
  const create = useMutation({
    mutationFn: () => call(api.POST('/api/v2/reputation/profiles/', { body: { site: Number(site), name } })),
    onSuccess: (profile) => {
      void qc.invalidateQueries({ queryKey: ['reputation'] });
      onDone(profile.id);
    },
  });
  return (
    <Stack>
      {create.error ? <Alert color="red">{errorText(create.error)}</Alert> : null}
      <Select
        label="Site"
        data={(sites.data ?? []).map((s) => ({ value: String(s.id), label: s.name || s.hostname }))}
        value={site}
        onChange={setSite}
      />
      <TextInput label="Name" description="How the studio calls it, e.g. the business's name" value={name} onChange={(e) => setName(e.currentTarget.value)} />
      <Button disabled={!site || !name.trim()} loading={create.isPending} onClick={() => create.mutate()}>
        Set up
      </Button>
    </Stack>
  );
}

export function ProfilePanel({ profileId, connecting }: { profileId: string; connecting?: boolean }) {
  const profile = useProfile(profileId);
  if (profile.isPending) return <Loader />;
  if (profile.isError) return <Alert color="red">{errorText(profile.error)}</Alert>;
  return <Profile key={profile.data.updated_at} profile={profile.data} returned={connecting} />;
}

function Profile({ profile, returned }: { profile: ReputationProfile; returned?: boolean }) {
  const api = useApi();
  const go = useGo();
  const qc = useQueryClient();
  const path = { params: { path: { public_id: profile.id } } };
  const refresh = () => qc.invalidateQueries({ queryKey: ['reputation'] });
  const [guidance, setGuidance] = useState(profile.reply_guidance);
  const [consent, setConsent] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) => call(api.PATCH('/api/v2/reputation/profiles/{public_id}/', { ...path, body })),
    onSuccess: refresh,
  });
  const connect = useMutation({
    mutationFn: () => call(api.POST('/api/v2/reputation/profiles/{public_id}/connect/', path)),
    onSuccess: (data) => setConsent(data.url),
  });
  const disconnect = useMutation({ mutationFn: () => call(api.POST('/api/v2/reputation/profiles/{public_id}/disconnect/', path)), onSuccess: refresh });
  const sync = useMutation({
    mutationFn: () => call(api.POST('/api/v2/reputation/profiles/{public_id}/sync/', path)),
    onSuccess: () => setTimeout(() => void refresh(), 2000),
  });
  const analyse = useMutation({
    mutationFn: () => call(api.POST('/api/v2/reputation/profiles/{public_id}/analyse/', path)),
    onSuccess: () => setTimeout(() => void refresh(), 3000),
  });
  const file = useQuery({
    queryKey: ['reputation', 'public-file', profile.id],
    queryFn: () => call(api.GET('/api/v2/reputation/profiles/{public_id}/public-file/', path)),
  });
  const remove = useMutation({
    mutationFn: () => call(api.DELETE('/api/v2/reputation/profiles/{public_id}/', path)),
    onSuccess: () => {
      void refresh();
      go({ to: 'reputation', tab: 'profiles' });
    },
  });
  const failure = patch.error ?? connect.error ?? disconnect.error ?? sync.error ?? analyse.error ?? remove.error;
  const snapshot = profile.snapshot;
  const can = profile.can_manage;

  return (
    <Stack>
      <Group gap="xs">
        <Badge color={stateOf(profile).color}>{stateOf(profile).label}</Badge>
        {profile.simulated ? <Badge color="grape">simulated Google</Badge> : null}
        <Text size="sm" c="dimmed">
          {[
            profile.site_name,
            profile.connected_as ? `connected as ${profile.connected_as}` : '',
            profile.synced_at ? `synced ${when(profile.synced_at)}` : '',
          ]
            .filter(Boolean)
            .join(' · ')}
          {profile.synced_at && !profile.sync_complete ? ' (the newest reviews only: there were more than a sync reads)' : ''}
        </Text>
      </Group>
      {returned && profile.connecting ? <Alert color="blue">Google sent its answer; the platform is finishing the connection…</Alert> : null}
      {profile.last_error ? (
        <Alert color="red" title="Needs attention">
          {profile.last_error}
        </Alert>
      ) : null}
      {failure ? <Alert color="red">{errorText(failure)}</Alert> : null}

      <Title order={5}>Connection</Title>
      <Group>
        <Button disabled={!can} loading={connect.isPending} onClick={() => connect.mutate()}>
          {profile.connected ? 'Connect again' : 'Connect with Google'}
        </Button>
        {consent ? (
          <Anchor href={consent} aria-label="Continue to Google">
            Continue to Google’s consent screen →
          </Anchor>
        ) : null}
        {profile.connected ? (
          <Button variant="subtle" color="red" disabled={!can} loading={disconnect.isPending} onClick={() => disconnect.mutate()}>
            Disconnect
          </Button>
        ) : null}
      </Group>
      {profile.connected ? (
        <Select
          label="Location"
          description="The business this profile is, among those the connection manages"
          data={profile.choices.map((c) => ({ value: c.location, label: [c.title, c.address].filter(Boolean).join(' — ') || c.location }))}
          value={profile.location || null}
          disabled={!can}
          onChange={(value) => patch.mutate({ location: value ?? '' })}
        />
      ) : null}

      <Title order={5}>Replies</Title>
      <Switch
        label="Auto draft — the reputation agent reads each new review and drafts a reply (never posts one)"
        checked={profile.auto_draft}
        disabled={!can}
        onChange={(e) => patch.mutate({ auto_draft: e.currentTarget.checked })}
      />
      <Switch
        label="Armed — approved replies and edits may go to Google"
        checked={profile.armed}
        disabled={!can || !profile.connected || !profile.location}
        onChange={(e) => patch.mutate({ armed: e.currentTarget.checked })}
      />
      {!profile.deployment_armed ? (
        <Text size="sm" c="dimmed">
          This deployment does not post to Google yet: its operator sets ZER0_GBP_PUBLISH.
        </Text>
      ) : null}
      <Textarea
        label="Guidance for every reply"
        description="A sign-off, a contact line for problems, a tone — the agent follows it and invents nothing it does not give"
        autosize
        minRows={2}
        value={guidance}
        disabled={!can}
        onChange={(e) => setGuidance(e.currentTarget.value)}
      />
      <Group>
        <Button variant="default" disabled={!can || guidance === profile.reply_guidance} loading={patch.isPending} onClick={() => patch.mutate({ reply_guidance: guidance })}>
          Save guidance
        </Button>
        <Button variant="default" disabled={!profile.connected || !profile.location} loading={sync.isPending} onClick={() => sync.mutate()}>
          Sync now
        </Button>
        <Button variant="default" loading={analyse.isPending} onClick={() => analyse.mutate()}>
          Read the unread reviews with AI
        </Button>
      </Group>
      {analyse.data ? <Text size="sm">{analyse.data.runs.length ? `${analyse.data.runs.length} review(s) being read.` : 'Every review is read.'}</Text> : null}

      {snapshot ? (
        <>
          <Title order={5}>The public profile</Title>
          <Table aria-label="The public profile">
            <Table.Tbody>
              {(
                [
                  ['Name', snapshot.title],
                  ['Category', [snapshot.category, ...(snapshot.categories ?? [])].filter(Boolean).join(', ')],
                  ['Address', snapshot.address],
                  ['Phone', snapshot.phone],
                  ['Website', snapshot.website],
                  ['Hours', (snapshot.hours ?? []).join('; ')],
                  ['Description', snapshot.description],
                ] as const
              ).map(([label, value]) => (
                <Table.Tr key={label}>
                  <Table.Th w={120}>{label}</Table.Th>
                  <Table.Td>{value || '—'}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          <Group gap="md">
            {snapshot.maps_uri ? (
              <Anchor href={snapshot.maps_uri}>{profile.simulated ? 'Open the simulated public profile' : 'Open on Google Maps'}</Anchor>
            ) : null}
            {snapshot.review_uri ? <Anchor href={snapshot.review_uri}>The link customers review with</Anchor> : null}
            {snapshot.pending_edits ? <Badge color="yellow">Google is reviewing an edit</Badge> : null}
          </Group>
          <Text size="xs" c="dimmed">
            The name, address and categories are changed in Google’s own interface: changing them can send a profile back to verification.
          </Text>
          <Edits profile={profile} />
        </>
      ) : null}

      <Title order={5}>The site’s reviews file</Title>
      <Text size="sm">
        The reviews you chose to show (switch “Show this review” on a review), Google’s average and count, and its links, as
        <code> _data/reviews.yml</code> for a Jekyll site. Commit it to the site to update what it shows.
      </Text>
      {file.data ? (
        <Anchor href={`data:text/yaml;charset=utf-8,${encodeURIComponent(file.data.content)}`} download="reviews.yml">
          Download reviews.yml
        </Anchor>
      ) : null}

      <Group justify="flex-end">
        <Button variant="subtle" color="red" disabled={!can} onClick={() => setRemoving(true)}>
          Remove the profile
        </Button>
      </Group>
      <Modal opened={removing} onClose={() => setRemoving(false)} title="Remove the profile?" closeButtonProps={{ 'aria-label': 'Close' }}>
        <Stack>
          <Text size="sm">
            The platform forgets this profile, its {profile.total_reviews} review(s) as read and every draft and edit, and gives the
            grant back to Google. Nothing on Google changes.
          </Text>
          <Button color="red" loading={remove.isPending} onClick={() => remove.mutate()}>
            Remove
          </Button>
        </Stack>
      </Modal>
    </Stack>
  );
}

function Edits({ profile }: { profile: ReputationProfile }) {
  const api = useApi();
  const qc = useQueryClient();
  const snapshot = profile.snapshot;
  const [values, setValues] = useState<Record<string, string>>({});
  const edits = useQuery({
    queryKey: ['reputation', 'edits', profile.id],
    queryFn: () => call(api.GET('/api/v2/reputation/edits/', { params: { query: { profile: profile.id, page_size: 20 } } })),
    refetchInterval: (query) => (query.state.data?.results.some((e) => e.status === 'applying') ? 1500 : false),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ['reputation'] });
  const propose = useMutation({
    mutationFn: () =>
      call(
        api.POST('/api/v2/reputation/edits/', {
          body: { profile: profile.id, changes: Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim())) },
        }),
      ),
    onSuccess: () => {
      setValues({});
      void refresh();
    },
  });
  if (!snapshot) return null;
  return (
    <Stack gap="xs">
      <Title order={5}>Edit the profile</Title>
      {propose.error ? <Alert color="red">{errorText(propose.error)}</Alert> : null}
      {EDITABLE.map((f) => (
        <TextInput
          key={f.name}
          label={f.label}
          description={f.description}
          placeholder={snapshot[f.name] || ''}
          value={values[f.name] ?? ''}
          disabled={!profile.can_manage}
          onChange={(e) => {
            const next = e.currentTarget.value;
            setValues((v) => ({ ...v, [f.name]: next }));
          }}
        />
      ))}
      <Group>
        <Button variant="light" disabled={!profile.can_manage || !Object.values(values).some((v) => v.trim())} loading={propose.isPending} onClick={() => propose.mutate()}>
          Propose the edit
        </Button>
      </Group>
      {(edits.data?.results ?? []).map((edit) => (
        <EditRow key={`${edit.id}-${edit.status}`} edit={edit} />
      ))}
    </Stack>
  );
}

function EditRow({ edit }: { edit: ReputationEdit }) {
  const api = useApi();
  const qc = useQueryClient();
  const [force, setForce] = useState(false);
  const path = { params: { path: { public_id: edit.id } } };
  const refresh = () => qc.invalidateQueries({ queryKey: ['reputation'] });
  const approve = useMutation({ mutationFn: () => call(api.POST('/api/v2/reputation/edits/{public_id}/approve/', path)), onSuccess: refresh });
  const reject = useMutation({ mutationFn: () => call(api.POST('/api/v2/reputation/edits/{public_id}/reject/', { ...path, body: { reason: '' } })), onSuccess: refresh });
  const apply = useMutation({ mutationFn: () => call(api.POST('/api/v2/reputation/edits/{public_id}/apply/', { ...path, body: { force } })), onSuccess: refresh });
  const status = editStatus(edit.status);
  const held = edit.blockers.filter((b) => !b.forceable || !force);
  const failure = approve.error ?? reject.error ?? apply.error;
  return (
    <Stack gap={4} p="xs" style={{ border: '1px solid var(--mantine-color-default-border)', borderRadius: 4 }}>
      <Group gap="xs">
        <Badge color={status.color}>{status.label}</Badge>
        <Text size="xs" c="dimmed">
          {edit.created_by ?? 'a person'} · {when(edit.created_at)}
        </Text>
      </Group>
      {Object.entries(edit.changes).map(([k, v]) => (
        <Text key={k} size="sm">
          <b>{k}</b>: {edit.base[k] || '(empty)'} → {v}
        </Text>
      ))}
      {edit.error ? <Text size="sm" c="red">{edit.error}</Text> : null}
      {failure ? <Text size="sm" c="red">{errorText(failure)}</Text> : null}
      {edit.blockers.length && edit.status !== 'draft' ? (
        <Text size="xs" c="dimmed">
          {edit.blockers.map((b) => b.message).join('; ')}
        </Text>
      ) : null}
      <Group gap="xs">
        {edit.status === 'draft' || edit.status === 'failed' ? (
          <Button size="xs" loading={approve.isPending} onClick={() => approve.mutate()}>
            Approve
          </Button>
        ) : null}
        {edit.status === 'approved' || edit.status === 'failed' ? (
          <Button size="xs" color="green" disabled={held.length > 0} loading={apply.isPending} onClick={() => apply.mutate()}>
            Apply to Google
          </Button>
        ) : null}
        {edit.blockers.some((b) => b.forceable) ? (
          <Checkbox size="xs" label="Apply over Google’s newer values" checked={force} onChange={(e) => setForce(e.currentTarget.checked)} />
        ) : null}
        {['draft', 'approved', 'failed'].includes(edit.status) ? (
          <Button size="xs" variant="subtle" color="orange" loading={reject.isPending} onClick={() => reject.mutate()}>
            Reject
          </Button>
        ) : null}
      </Group>
    </Stack>
  );
}
