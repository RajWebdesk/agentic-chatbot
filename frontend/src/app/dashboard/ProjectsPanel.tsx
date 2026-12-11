"use client";

import { useAuth } from "@clerk/nextjs";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import type { ProjectDetail, ProjectListItem } from "../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../lib/useDashboardApi";

export default function ProjectsPanel() {
  const api = useDashboardApi();
  const { isLoaded, isSignedIn } = useAuth();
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
      router.push(`/dashboard/projects/${created.id}`); // you become the owner of what you create
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  }

  return (
    <section>
      {problem && <p role="alert">{problem}</p>}
      {projects === null && !problem && <p>Loading your projects…</p>}
      {projects?.length === 0 && <p>You are not a member of any project yet. Create your first one below.</p>}
      {projects && projects.length > 0 && (
        <ul>
          {projects.map((project) => (
            <li key={project.id}>
              <Link href={`/dashboard/projects/${project.id}`}>{project.name}</Link> — {project.my_role}
              {project.status === "suspended" ? " (suspended)" : ""}
            </li>
          ))}
        </ul>
      )}
      <h2>Create a project</h2>
      <form onSubmit={create}>
        <label>
          Name{" "}
          <input value={name} maxLength={200} onChange={(event) => setName(event.target.value)} required />
        </label>{" "}
        <button type="submit" disabled={busy || !name.trim()}>
          {busy ? "Creating…" : "Create project"}
        </button>
      </form>
    </section>
  );
}
