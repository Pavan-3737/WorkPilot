"""Optional Fetch.ai uAgents wrapper. Not started by the offline web demo."""

import os

from uagents import Agent, Context, Model

from app.agents.repair_agent import RepairSpecialist


class RepairMessage(Model):
    service: str = ""
    issue: str = ""
    location: str = ""
    preferred_time: str = ""


class ProposalMessage(Model):
    proposal_json: str


seed = os.environ.get("FETCH_AGENT_SEED")
if not seed:
    raise RuntimeError("Set FETCH_AGENT_SEED locally before starting this optional agent.")

agent = Agent(name="workpilot-repair-specialist", seed=seed, port=8001)
specialist = RepairSpecialist()


@agent.on_message(model=RepairMessage, replies=ProposalMessage)
async def handle_repair_request(
    ctx: Context, sender: str, msg: RepairMessage
) -> None:
    """Handle a structured request; all business decisions remain deterministic."""
    import json

    proposal = specialist.handle(msg.dict())
    ctx.logger.info("Prepared simulated repair proposal for %s", sender)
    await ctx.send(sender, ProposalMessage(proposal_json=json.dumps(proposal)))


if __name__ == "__main__":
    agent.run()
