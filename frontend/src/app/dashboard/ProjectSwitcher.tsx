"use client";

import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import type { ProjectListItem } from "../../lib/dashboardApi";
import { useDashboardApi } from "../../lib/useDashboardApi";
import { useSignedIn } from "../../lib/useSignedIn";

// Lists only the projects the backend says this person belongs to (authorized switching, task 7.5).
// The project in the address bar is only a convenience: every request is checked by the backend again.
export default function ProjectSwitcher() {
  const api = useDashboardApi();
  const { isLoaded, isSignedIn } = useSignedIn();
  const router = useRouter();
  const params = useParams<{ id?: string }>();
  const [projects, setProjects] = useState<ProjectListItem[]>([]);

  useEffect(() => {
    if (!isLoaded || !isSignedIn) return;
    let cancelled = false;
    api<{ projects: ProjectListItem[] }>("/api/projects")
      .then((value) => !cancelled && setProjects(value.projects))
      .catch(() => !cancelled && setProjects([]));
    return () => {
      cancelled = true;
    };
  }, [api, isLoaded, isSignedIn, params.id]);

  if (projects.length === 0) return null;
  return (
    <label className="switcher">
      Project
      <select
        value={params.id ?? ""}
        onChange={(event) => router.push(event.target.value ? `/dashboard/projects/${event.target.value}` : "/dashboard")}
      >
        <option value="">All projects</option>
        {projects.map((project) => (
          <option key={project.id} value={project.id}>
            {project.name} ({project.my_role})
          </option>
        ))}
      </select>
    </label>
  );
}
