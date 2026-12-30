"""Cortex API Routes."""

from cortex.api.routes import (
    admin_auth,
    admin_panel,
    chat,
    conversation,
    debug,
    goals,
    health,
    minions,
    notifications,
    sessions,
)

# Export routers for inclusion in FastAPI app
health_router = health.router
chat_router = chat.router
conversation_router = conversation.router
debug_router = debug.router
sessions_router = sessions.router
goals_router = goals.router
minions_router = minions.router
admin_auth_router = admin_auth.router
admin_panel_router = admin_panel.router
notifications_router = notifications.router

__all__ = [
    "health_router",
    "chat_router",
    "conversation_router",
    "debug_router",
    "sessions_router",
    "goals_router",
    "minions_router",
    "admin_auth_router",
    "admin_panel_router",
    "notifications_router",
]
