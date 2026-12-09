import AgentChat from "../components/AgentChat";

export default function AssistantPage() {
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">AI HR ASSISTANT</div>
          <h1>HR assistant</h1>
          <p className="muted">Leave queue, who's away, people search, notifications and recruitment: jobs, candidates, shortlists, interview outcomes and scheduling. Each question goes to the matching specialist; changes wait for your Confirm.</p>
        </div>
      </div>
      <AgentChat isHr history />
    </div>
  );
}
