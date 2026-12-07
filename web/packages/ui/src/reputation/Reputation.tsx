// The Reputation workspace: a site's Google Business Profile — its reviews
// and the replies waiting for them, what the reviews say, and the profiles
// themselves (connection, switches, the public profile and its edits, the
// site's reviews file). A review and a profile open in a drawer beside it;
// opening one asks the host to go to it ({ to: 'reputation-review' } /
// { to: 'reputation-profile' }), so each has an address — Google's consent
// screen returns the person to their profile's.
import { Alert, Drawer, Stack, Tabs } from '@mantine/core';
import { useState } from 'react';

import { useGo, type ReputationTab } from '../context';
import { Insights } from './Insights';
import { ProfilePanel, Profiles } from './Profiles';
import { ReviewPanel } from './ReviewPanel';
import { Reviews } from './Reviews';
import { useProfiles } from './shared';

interface Props {
  siteId?: number;
  tab?: ReputationTab;
  reviewId?: string;
  profileId?: string;
  /** The person just came back from Google's consent screen. */
  connecting?: boolean;
}

export function Reputation({ siteId, tab: firstTab, reviewId, profileId, connecting }: Props) {
  const go = useGo();
  const profiles = useProfiles(siteId);
  const simulated = profiles.data?.results.some((p) => p.simulated) ?? false;
  const [tab, setTab] = useState<string | null>(firstTab ?? (profileId ? 'profiles' : 'reviews'));
  const [named, setNamed] = useState(firstTab);
  if (firstTab !== named) {
    setNamed(firstTab);
    if (firstTab) setTab(firstTab);
  }
  return (
    <Stack>
      {simulated ? (
        <Alert color="grape" title="Simulated Business Profile">
          This platform talks to a simulated Business Profile (ZER0_GBP_SIMULATOR), not to Google: the business and its reviews
          are fictional, and nothing here reaches Google.
        </Alert>
      ) : null}
      <Tabs value={tab} onChange={setTab} keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="reviews">Reviews</Tabs.Tab>
          <Tabs.Tab value="insights">Insights</Tabs.Tab>
          <Tabs.Tab value="profiles">Profiles</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="reviews" pt="md">
          <Stack>
            <Reviews siteId={siteId} />
          </Stack>
        </Tabs.Panel>
        <Tabs.Panel value="insights" pt="md">
          <Insights siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="profiles" pt="md">
          <Profiles siteId={siteId} />
        </Tabs.Panel>
      </Tabs>
      <Drawer
        opened={reviewId !== undefined}
        onClose={() => go({ to: 'reputation' })}
        position="right"
        size="xl"
        title="Review"
        closeButtonProps={{ 'aria-label': 'Close the review' }}
      >
        {reviewId ? <ReviewPanel reviewId={reviewId} /> : null}
      </Drawer>
      <Drawer
        opened={profileId !== undefined}
        onClose={() => go({ to: 'reputation', tab: 'profiles' })}
        position="right"
        size="xl"
        title="Profile"
        closeButtonProps={{ 'aria-label': 'Close the profile' }}
      >
        {profileId ? <ProfilePanel profileId={profileId} connecting={connecting} /> : null}
      </Drawer>
    </Stack>
  );
}
