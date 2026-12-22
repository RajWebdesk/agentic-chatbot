import MeCard from "./MeCard";
import ProjectsPanel from "./ProjectsPanel";

export default function DashboardPage() {
  return (
    <div className="stack">
      <div>
        <h1>Projects</h1>
        <MeCard />
      </div>
      <ProjectsPanel />
    </div>
  );
}
