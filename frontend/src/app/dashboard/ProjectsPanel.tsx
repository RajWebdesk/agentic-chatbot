"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import type { ProjectDetail, ProjectListItem } from "../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../lib/useDashboardApi";
import { useSignedIn } from "../../lib/useSignedIn";

export default function ProjectsPanel() {
  const api = useDashboardApi();
  const { isLoaded, isSignedIn } = useSignedIn();
  const router = useRouter();
  const [projects, setProjects] = useState<ProjectListItem[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!isLoaded || !isSignedIn) return;
    let cancelled = false;
    api<{ projects: ProjectListItem[] }>("/api/projects")
      .then((value) => !cancelled && setProjects(value.projects))
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, isLoaded, isSignedIn]);

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true);
    setProblem(null);
    try {
      const created = await api<ProjectDetail>("/api/projects", jsonInit("POST", { name: name.trim() }));
      setName(""); // this page stays alive behind the next one, so leave the form ready for the way back
      setBusy(false);
      setProjects((current) => (current ? [...current, { ...created, my_role: "owner" }] : current));
      router.push(`/dashboard/projects/${created.id}`); // you become the owner of what you create
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  }

  return (
    <section className="stack">
      {problem && <p role="alert">{problem}</p>}
      {projects === null && !problem && <p className="muted">Loading your projects…</p>}
      {projects?.length === 0 && <p className="empty">You are not a member of any project yet. Create your first one below.</p>}
      {projects && projects.length > 0 && (
        <ul className="tiles">
          {projects.map((project) => (
            <li key={project.id}>
              <Link href={`/dashboard/projects/${project.id}`} className="tile">
                <h2>{project.name}</h2>
                <span className="status-line">
                  <span className="badge">{project.my_role}</span>
                  <span className={project.status === "suspended" ? "badge badge-warn" : "badge badge-ok"}>{project.status}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      <div className="card">
        <h2>Create a project</h2>
        <form onSubmit={create} className="inline-form">
          <input
            value={name}
            maxLength={200}
            onChange={(event) => setName(event.target.value)}
            placeholder="Project name"
            aria-label="Project name"
            required
          />
          <button type="submit" className="btn-primary" disabled={busy || !name.trim()}>
            {busy ? "Creating…" : "Create project"}
          </button>
        </form>
      </div>
    </section>
  );
}
