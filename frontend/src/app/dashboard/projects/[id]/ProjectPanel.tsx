"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { canEdit, canManageProject, type ProjectDetail } from "../../../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../../../lib/useDashboardApi";
import { useSignedIn } from "../../../../lib/useSignedIn";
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

// The side menu. Each entry shows one section; the choice is kept in the address (#store, #team ...) so it can be
// bookmarked and survives a reload. Conversations are a page of their own.
const MENU: { group: string; items: [anchor: string, label: string, about: string][] }[] = [
  {
    group: "Activity",
    items: [
      ["usage", "Overview", "How much the assistant has been used."],
      ["requests", "Customer requests", "People who asked for your team, and returns to review."],
    ],
  },
  {
    group: "Setup",
    items: [
      ["store", "Store connection", "The shop whose products the assistant answers from."],
      ["websites", "Allowed websites", "The only websites where your chat widget will work."],
      ["widget", "Chat widget", "Add the chat bubble to your website."],
    ],
  },
  {
    group: "Assistant",
    items: [
      ["settings", "Settings", "Names, greeting and how the assistant answers."],
      ["abilities", "Abilities", "What the assistant may do for customers."],
      ["knowledge", "Knowledge base", "Policies and FAQs the assistant can quote."],
      ["ai", "AI settings in force", "What is actually being used right now."],
    ],
  },
  {
    group: "Project",
    items: [
      ["team", "Team", "Who can see and change this project."],
      ["manage", "Manage project", "Rename, suspend or change the widget id."],
    ],
  },
];
const PAGES = MENU.flatMap((entry) => entry.items);

function watchHash(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}
const readHash = () => window.location.hash.slice(1);
const noHash = () => "";

// One project: its settings, allowed websites and owner-only controls (plan tasks 7.4, 7.5). What a person may CHANGE
// is decided by the backend on every request; the role here only hides buttons they could not use.
export default function ProjectPanel() {
  const { id } = useParams<{ id: string }>();
  const api = useDashboardApi();
  const { isLoaded, isSignedIn } = useSignedIn();
  // Remember WHICH project was loaded, so switching projects never shows the previous one's data for a moment.
  const [loaded, setLoaded] = useState<ProjectDetail | null>(null);
  const [failure, setFailure] = useState<{ id: string; message: string } | null>(null);
  const [actionProblem, setActionProblem] = useState<string | null>(null);
  const project = loaded && loaded.id === id ? loaded : null;
  const problem = actionProblem ?? (failure && failure.id === id ? failure.message : null);
  const [notice, setNotice] = useState<string | null>(null);
  // Which section the last action came from, so its message is shown right under that section's heading (not far away at the top).
  const [area, setArea] = useState<string | null>(null);
  const hash = useSyncExternalStore(watchHash, readHash, noHash);
  const active = PAGES.some(([anchor]) => anchor === hash) ? hash : PAGES[0][0];

  // On a narrow screen the menu is one scrolling row: keep the chosen entry in sight.
  const loadedId = project?.id;
  useEffect(() => {
    const menu = document.querySelector<HTMLElement>(".sidenav");
    const chosen = menu?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!menu || !chosen || menu.scrollWidth <= menu.clientWidth) return;
    menu.scrollLeft += chosen.getBoundingClientRect().left - menu.getBoundingClientRect().left - menu.clientWidth / 3;
  }, [active, loadedId]);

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
        return true;
      } catch (error) {
        setActionProblem((error as Error).message);
        return false;
      }
    },
    [],
  );

  if (problem && !project)
    return (
      <p role="alert">
        {problem} {problem === "Please sign in again." && <Link href="/sign-in">Sign in</Link>}
      </p>
    );
  if (!project) return <p className="muted">Loading project…</p>;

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
      <div className="page-head">
        <div>
          <div className="title-row">
            <h1>{project.name}</h1>
            <span className={project.status === "suspended" ? "badge badge-warn" : "badge badge-ok"}>{project.status}</span>
            <span className="badge">{role}</span>
          </div>
          {!canEdit(role) && <p className="muted">You can look, but not change anything.</p>}
        </div>
      </div>
      <div className="workspace">
        <nav className="sidenav" aria-label="Sections of this project">
          {MENU.map((entry) => (
            <div key={entry.group} className="sidenav-group">
              <span className="sidenav-title">{entry.group}</span>
              {entry.items.map(([anchor, label]) => (
                <a key={anchor} href={`#${anchor}`} aria-current={active === anchor ? "page" : undefined}>
                  {label}
                </a>
              ))}
              {entry.group === "Activity" && <Link href={`/dashboard/projects/${project.id}/conversations`}>Conversations</Link>}
            </div>
          ))}
        </nav>
        <div className="panel">
          {area === null && problem && <p role="alert">{problem}</p>}
          {area === null && notice && <p role="status">{notice}</p>}
          <Panel anchor="usage" active={active}>
            <UsageSection projectId={project.id} />
          </Panel>
          <Panel anchor="requests" active={active}>
            <RequestsSection projectId={project.id} />
          </Panel>
          <Panel anchor="store" active={active}>
            <StoreSection projectId={project.id} widgetId={project.public_widget_id} editable={canEdit(role)} />
          </Panel>
          <Panel anchor="websites" active={active}>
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
          </Panel>
          <Panel anchor="widget" active={active}>
            <p>
              Public widget id: <code>{project.public_widget_id}</code> (safe to show; it only works from your allowed websites).
            </p>
            <WidgetSnippet widgetId={project.public_widget_id} />
          </Panel>
          <Panel anchor="settings" active={active}>
            <SettingsForm
              settings={project.settings}
              editable={canEdit(role)}
              onSave={(changes) =>
                run(() => api<ProjectDetail>(`/api/projects/${id}/settings`, jsonInit("PATCH", changes)), "Settings saved.", "settings")
              }
            />
            {feedback("settings")}
          </Panel>
          <Panel anchor="abilities" active={active}>
            <AbilitiesSection
              settings={project.settings}
              editable={canEdit(role)}
              onSave={(changes) =>
                run(() => api<ProjectDetail>(`/api/projects/${id}/settings`, jsonInit("PATCH", changes)), "Abilities saved.", "abilities")
              }
            />
            {feedback("abilities")}
          </Panel>
          <Panel anchor="knowledge" active={active}>
            <KnowledgeSection projectId={project.id} editable={canEdit(role)} />
          </Panel>
          <Panel anchor="ai" active={active}>
            <AiConfigSection projectId={project.id} />
          </Panel>
          <Panel anchor="team" active={active}>
            <TeamPanel projectId={project.id} myRole={role} />
          </Panel>
          <Panel anchor="manage" active={active}>
            {!canEdit(role) && <p className="muted">Only an owner or admin can change the project.</p>}
            {canEdit(role) && (
              <ManageRow title="Project name" about={project.name}>
                <button onClick={rename}>Rename project</button>
              </ManageRow>
            )}
            {canManageProject(role) && (
              <>
                <ManageRow title="Widget id" about="The old id stops working at once; update your website afterwards.">
                  <button className="btn-danger" onClick={rotate}>
                    Create a new widget id
                  </button>
                </ManageRow>
                <ManageRow title="Project status" about="While suspended, the chat widget stops answering.">
                  {project.status === "active" ? (
                    <button className="btn-danger" onClick={() => setStatus("suspended")}>
                      Suspend project
                    </button>
                  ) : (
                    <button className="btn-primary" onClick={() => setStatus("active")}>
                      Re-activate project
                    </button>
                  )}
                </ManageRow>
              </>
            )}
          </Panel>
        </div>
      </div>
    </>
  );
}

// Every section stays mounted (only the chosen one is shown), so half-typed text is not lost when switching.
function Panel({ anchor, active, children }: { anchor: string; active: string; children: ReactNode }) {
  const [, label, about] = PAGES.find(([key]) => key === anchor)!;
  return (
    <section className="panel" hidden={active !== anchor} aria-label={label}>
      <div className="panel-head">
        <h2>{label}</h2>
        <p className="muted">{about}</p>
      </div>
      <div className="card">{children}</div>
    </section>
  );
}

function ManageRow({ title, about, children }: { title: string; about: string; children: ReactNode }) {
  return (
    <div className="row">
      <span className="row-text">
        <strong>{title}</strong>
        <small>{about}</small>
      </span>
      {children}
    </div>
  );
}
