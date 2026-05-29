import asyncio
from relaycoder.config import get_settings
from relaycoder.core.relay_manager import RelayManager
from relaycoder.core.state import AgentRole

async def main():
    settings = get_settings()
    relay = RelayManager(settings)
    
    # Check model routing
    decision = relay.model_router.route(AgentRole.PLANNER)
    print("Planner routed to:", decision.model)
    
    # Check agent creation
    agents = relay._make_agents("fallback")
    print("PlannerAgent model:", agents[AgentRole.PLANNER].model)
    
    # Mock complete to see what is passed
    async def mock_complete(messages, model=None, **kwargs):
        print("ProviderManager.complete called with model:", model)
        return type('MockResult', (), {'success': True, 'token_usage': None})()
        
    agents[AgentRole.PLANNER].client.complete = mock_complete
    await agents[AgentRole.PLANNER].call_llm([{"role": "user", "content": "hello"}])

asyncio.run(main())
