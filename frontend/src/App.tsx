import { useCallback, useEffect, useState } from "react";
import { api } from "./api/client";
import { Layout, NavTab } from "./components/Layout";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { CampaignsPage } from "./pages/CampaignsPage";
import { DailyOpportunitiesPage } from "./pages/DailyOpportunitiesPage";
import { DistributionPage } from "./pages/DistributionPage";
import { EditorReviewPage } from "./pages/EditorReviewPage";
import { IngestionMomentsPage } from "./pages/IngestionMomentsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SystemPage } from "./pages/SystemPage";
import {
  BackgroundJob,
  Campaign,
  CampaignSubmission,
  ClipItem,
  DistributionJob,
  EditingTemplate,
  MomentCandidate,
  SourceMedia,
  SystemStatus,
} from "./types";

export function App() {
  const [tab, setTab] = useState<NavTab>("overview");
  const [selectedClipId, setSelectedClipId] = useState<number | null>(null);

  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [sources, setSources] = useState<SourceMedia[]>([]);
  const [moments, setMoments] = useState<MomentCandidate[]>([]);
  const [templates, setTemplates] = useState<EditingTemplate[]>([]);
  const [clips, setClips] = useState<ClipItem[]>([]);
  const [distJobs, setDistJobs] = useState<DistributionJob[]>([]);
  const [submissions, setSubmissions] = useState<CampaignSubmission[]>([]);
  const [analytics, setAnalytics] = useState<any>(null);
  const [jobs, setJobs] = useState<BackgroundJob[]>([]);
  const [system, setSystem] = useState<SystemStatus | null>(null);

  const [refreshError, setRefreshError] = useState("");
  const refreshAll = useCallback(async () => {
    try {
      const [c, s, m, t, cl, dj, sub, an, jb, sys] = await Promise.all([
        api.listCampaigns(true),
        api.listSources(),
        api.listMoments(),
        api.listTemplates(),
        api.listClips(),
        api.listDistributionJobs(),
        api.listSubmissions(),
        api.getAnalyticsSummary(),
        api.listJobs(),
        api.getSystemStatus(),
      ]);
      setCampaigns(c);
      setSources(s);
      setMoments(m);
      setTemplates(t);
      setClips(cl);
      setDistJobs(dj);
      setSubmissions(sub);
      setAnalytics(an);
      setJobs(jb);
      setSystem(sys);
      setRefreshError("");
    } catch (error) {
      setRefreshError(error instanceof Error ? error.message : "Could not refresh ClipFlow data.");
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  // Poll lightly only when jobs are actively queued/running
  const activeJobsCount = jobs.filter((j) => j.status === "queued" || j.status === "running").length;
  useEffect(() => {
    if (activeJobsCount === 0) return;
    const timer = setInterval(() => {
      refreshAll();
    }, 3000);
    return () => clearInterval(timer);
  }, [activeJobsCount, refreshAll]);

  const hardwareLabel = system
    ? `${system.hardware.active_profile} • ${system.hardware.video_encoder}`
    : "Local Workstation";

  return (
    <Layout
      activeTab={tab}
      onSelectTab={setTab}
      activeJobsCount={activeJobsCount}
      hardwareLabel={hardwareLabel}
    >
      {refreshError && <div role="alert" className="alert alert-error">Refresh failed. {refreshError} <button onClick={refreshAll}>Retry</button></div>}
      {tab === "overview" && (
        <OverviewPage
          campaigns={campaigns}
          clips={clips}
          jobs={jobs}
          analytics={analytics}
          system={system}
          onNavigate={setTab}
        />
      )}
      {tab === "opportunities" && (
        <DailyOpportunitiesPage
          creatorCountry={system?.settings.creator_country || system?.settings.user_country || "IN"}
          audienceCountry={system?.settings.audience_country || "GLOBAL"}
          onRefresh={refreshAll}
          onSelectForProduction={() => setTab("ingestion")}
        />
      )}
      {tab === "campaigns" && (
        <CampaignsPage
          campaigns={campaigns}
          userCountry={system?.settings.creator_country || system?.settings.user_country || "IN"}
          onRefresh={refreshAll}
        />
      )}
      {tab === "ingestion" && (
        <IngestionMomentsPage
          sources={sources}
          campaigns={campaigns}
          templates={templates}
          moments={moments}
          onRefresh={refreshAll}
          onOpenClipInStudio={(clipId) => {
            setSelectedClipId(clipId);
            setTab("studio");
          }}
        />
      )}
      {tab === "studio" && (
        <EditorReviewPage
          clips={clips}
          sources={sources}
          campaigns={campaigns}
          templates={templates}
          selectedClipId={selectedClipId}
          onSelectClip={setSelectedClipId}
          onRefresh={refreshAll}
        />
      )}
      {tab === "distribution" && (
        <DistributionPage
          clips={clips}
          campaigns={campaigns}
          distributionJobs={distJobs}
          submissions={submissions}
          onRefresh={refreshAll}
        />
      )}
      {tab === "analytics" && (
        <AnalyticsPage clips={clips} analytics={analytics} onRefresh={refreshAll} />
      )}
      {tab === "system" && <SystemPage system={system} jobs={jobs} onRefresh={refreshAll} />}
    </Layout>
  );
}

export default App;
