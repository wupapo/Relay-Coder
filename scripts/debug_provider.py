import asyncio
from relaycoder.config import get_settings
from relaycoder.core.relay_manager import RelayManager

async def main():
    settings = get_settings()
    relay = RelayManager(settings)
    pm = relay.provider_manager
    
    # Mock OpenRouter complete
    for _, p in pm._providers:
        if p.name == "openrouter":
            async def mock_or_complete(*args, model=None, **kwargs):
                print(f"OpenRouter called with model: {model}")
                return type('MockResult', (), {'success': False, 'error': 'Mock HTTP 402', 'model': model})()
            p.complete = mock_or_complete
        if p.name == "opencode":
            async def mock_oc_complete(*args, model=None, **kwargs):
                print(f"OpenCode called with model: {model}")
                return type('MockResult', (), {'success': True, 'error': None, 'model': model})()
            p.complete = mock_oc_complete
            
    await pm.complete([{"role": "user", "content": "hi"}], model="minimax/minimax-m2.5:free")

asyncio.run(main())
