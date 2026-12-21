"use client";

import { useAuth } from "@clerk/nextjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { canEdit, canManageProject, type ProjectDetail } from "../../../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../../../lib/useDashboardApi";
import AbilitiesSection from "./AbilitiesSection";
import AiConfigSection from "./AiConfigSection";
import KnowledgeSection from "./KnowledgeSection";
import OriginsEditor from "./OriginsEditor";
import RequestsSection from "./RequestsSection";
import SettingsForm from "./SettingsForm";
import StoreSection from "./StoreSection";
import TeamPanel from "./TeamPanel";
import UsageSection from "./UsageSection";
import WidgetSnippet from "./WidgetSnippet";

const SECTIONS: [string, string][] = [
  ["Conversations", "conversations"],
  ["Usage", "usage"],
  ["Customer requests", "requests"],
  ["Settings", "settings"],
  ["Assistant abilities", "abilities"],
  ["Allowed websites", "websites"],
  ["AI settings in force", "ai"],
  ["Store connection", "store"],
  ["Knowledge base", "knowledge"],
  ["Team", "team"],
  ["Chat widget", "widget"],
];

// One project: its settings, allowed websites and owner-only controls (plan tasks 7.4, 7.5). What a person may CHANGE
// is decided by the backend on every request; the role here only hides buttons they could not use.
export default function ProjectPanel() {
  const { id } = useParams<{ id: string }>();
  const api = useDashboardApi();
  const { isLoaded, isSignedIn } = useAuth();
  // Remember WHICH project was loaded, so switching projects never shows the previous one's data for a moment.
  const [loaded, setLoaded] = useState<ProjectDetail | null>(null);
  const [failure, setFailure] = useState<{ id: string; message: string } | null>(null);
  const [actionProblem, setActionProblem] = useState<string | null>(null);
  const project = loaded && loaded.id === id ? loaded : null;
  const problem = actionProblem ?? (failure && failure.id === id ? failure.message : null);
  const [notice, setNotice] = useState<string | null>(null);
  // Which section the last action came from, so its message is shown right under that section's heading (not far away at the top).
  const [area, setArea] = useState<string | null>(null);

  useEffect(() => {
    if (!isLoaded || !isSignedIn) return;
    let cancelled = false;
    api<ProjectDetail>(`/api/projects/${id}`)
      .then((value) => !cancelled && setLoaded(value))
      .catch((error: Error) => !cancelled && setFailure({ id, message: error.message }));
    return () => {
      cancelled = true;
    };
  }, [api, id, isLoaded, isSignedIn]);

  const run = useCallback(
    async (action: () => Promise<ProjectDetail>, done: string, where: string | null = null) => {
      setActionProblem(null);
      setNotice(null);
      setArea(where);
      try {
        setLoaded(await action());
        setNotice(done);
      } catch (error) {
        setActionProblem((error as Error).message);
      }
    },
    [],
  );

  if (problem && !project) return <p role="alert">{problem}</p>;
  if (!project) return <p>Loading project…</p>;

  const role = project.my_role;
  const feedback = (where: string) =>
    area === where && (
      <>
        {problem && <p role="alert">{problem}</p>}
        {notice && <p role="status">{notice}</p>}
      </>
    );
  const rename = () => {
    const name = window.prompt("New project name", project.name)?.trim();
    if (name && name !== project.name) void run(() => api<ProjectDetail>(`/api/projects/${id}`, jsonInit("PATCH", { name })), "Renamed.");
  };
  const setStatus = (status: "active" | "suspended") => {
    const sure = status === "active" || window.confirm("Suspend this project? Its chat widget stops answering until you re-activate it.");
    if (sure) void run(() => api<ProjectDetail>(`/api/projects/${id}`, jsonInit("PATCH", { status })), status === "active" ? "Re-activated." : "Suspended.");
  };
  const rotate = () => {
    if (window.confirm("Give this project a new widget id? The old id stops opening chats at once, so update it wherever it is installed."))
      void run(() => api<ProjectDetail>(`/api/projects/${id}/widget-id/rotate`, jsonInit("POST")), "New widget id created.");
  };

  return (
    <>
      <h1>
        {project.name} {project.status === "suspended" && <small>(suspended)</small>}
      </h1>
      <p>
        Your role: <strong>{role}</strong>
        {!canEdit(role) && " — you can look, but not change anything."}
      </p>
      <nav aria-label="Sections of this project">
        {SECTIONS.map(([label, anchor], index) => (
          <span key={anchor}>
            {index > 0 && " · "}
            <a href={`#${anchor}`}>{label}</a>
          </span>
        ))}
      </nav>
      {area === null && problem && <p role="alert">{problem}</p>}
      {area === null && notice && <p role="status">{notice}</p>}

      <h2 id="conversations">Conversations</h2>
      <p>
        <Link href={`/dashboard/projects/${project.id}/conversations`}>Read the conversation history</Link>
      </p>

      <h2 id="usage">Usage</h2>
      <UsageSection projectId={project.id} />

      <h2 id="requests">Customer requests</h2>
      <RequestsSection projectId={project.id} />

      <h2 id="settings">Settings</h2>
      {feedback("settings")}
      <SettingsForm
        key={project.settings.updated_at}
        settings={project.settings}
        editable={canEdit(role)}
        onSave={(changes) =>
          run(() => api<ProjectDetail>(`/api/projects/${id}/settings`, jsonInit("PATCH", changes)), "Settings saved.", "settings")
        }
      />

      <h2 id="abilities">Assistant abilities</h2>
      {feedback("abilities")}
      <AbilitiesSection
        key={project.settings.updated_at}
        settings={project.settings}
        editable={canEdit(role)}
        onSave={(changes) =>
          run(() => api<ProjectDetail>(`/api/projects/${id}/settings`, jsonInit("PATCH", changes)), "Abilities saved.", "abilities")
        }
      />

      <h2 id="websites">Allowed websites</h2>
      {feedback("websites")}
      <OriginsEditor
        origins={project.origins}
        editable={canEdit(role)}
        onAdd={(origin) =>
          run(async () => {
            await api(`/api/projects/${id}/origins`, jsonInit("POST", { origin }));
            return api<ProjectDetail>(`/api/projects/${id}`);
          }, "Website added.", "websites")
        }
        onRemove={(originId) =>
          run(async () => {
            await api(`/api/projects/${id}/origins/${originId}`, { method: "DELETE" });
            return api<ProjectDetail>(`/api/projects/${id}`);
          }, "Website removed.", "websites")
        }
      />

      <h2 id="ai">AI settings in force</h2>
      <AiConfigSection projectId={project.id} />

      <h2 id="store">Store connection</h2>
      <StoreSection projectId={project.id} editable={canEdit(role)} />

      <h2 id="knowledge">Knowledge base</h2>
      <KnowledgeSection projectId={project.id} editable={canEdit(role)} />

      <h2 id="team">Team</h2>
      <TeamPanel projectId={project.id} myRole={role} />

      <h2 id="widget">Chat widget</h2>
      <p>
        Public widget id: <code>{project.public_widget_id}</code> (safe to show; it only works from the websites above).
      </p>
      <WidgetSnippet widgetId={project.public_widget_id} />
      {canEdit(role) && <button onClick={rename}>Rename project</button>}
      {canManageProject(role) && (
        <p>
          <button onClick={rotate}>Create a new widget id</button>{" "}
          {project.status === "active" ? (
            <button onClick={() => setStatus("suspended")}>Suspend project</button>
          ) : (
            <button onClick={() => setStatus("active")}>Re-activate project</button>
          )}
        </p>
      )}
    </>
  );
}
