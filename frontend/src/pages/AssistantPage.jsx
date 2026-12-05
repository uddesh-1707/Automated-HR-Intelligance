import AgentChat from "../components/AgentChat";

export default function AssistantPage() {
  return (
    <div>
      <div className="page-heading">
        <div>
          <div className="eyebrow">AI HR ASSISTANT</div>
          <h1>HR assistant</h1>
          <p className="muted">Leave queue, who's away, people search and notifications. For jobs and candidates, use the Recruitment assistant (✦, bottom right).</p>
        </div>
      </div>
      <AgentChat isHr />
    </div>
  );
}
