import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from models.conversation import Conversation, ConversationMessage
from models.user_profile import UserProfile
from .prompts import SYSTEM_PROMPT, TITLES_SYSTEM_PROMPT
from . import functions as fn
from utils import logger
from secure import scrub
from langchain_core.messages import HumanMessage, AIMessage, ToolMessage, SystemMessage

# Tool schemas. bind_tools accepts Pydantic classes directly: the class name is the tool name
# and the docstring is its description.
class get_workouts(BaseModel):
    """Fetch all workouts within a given date range."""
    date_from: str = Field(description="The start date for the date range.")
    date_to: str = Field(description="The end date for the date range.")

class get_workout_details(BaseModel):
    """Get the full details for one specific workout."""
    workout_id: str = Field(description="The ID of the workout to retrieve details for.")

class get_streaks(BaseModel):
    """Get the current streak, the best streak, and the rest days."""

class get_goals(BaseModel):
    """Get an array of goals with their progress percentage."""

class get_chart_data(BaseModel):
    """Get the aggregated data series for charting workout metrics."""
    metric: str = Field(description="The metric to display on the chart. Must be one of: totalSkips, avgSkipsPerMin, calories, trips")
    chart_type: str = Field(description="The type of chart to display. Must be one of: bar, area")
    time_range: str = Field(description="The time range for the chart data. Must be one of: 7d, 30d, 90d")

class create_workout(BaseModel):
    """Create a new workout for the user based on provided metrics."""
    duration: int = Field(description="Duration of the workout in seconds.")
    total_skips: int = Field(description="Total number of skips during the workout.")
    date: Optional[str] = Field(None, description="Optional date of the workout in ISO format. Leave empty for the current date/time.")
    avg_skips_per_minute: Optional[float] = Field(None, description="Optional average skips per minute.")
    trips: Optional[int] = Field(0, description="Optional number of times tripped.")
    calories: Optional[float] = Field(None, description="Optional calories burned.")
    heart_rate_avg: Optional[int] = Field(None, description="Optional average heart rate.")
    heart_rate_max: Optional[int] = Field(None, description="Optional maximum heart rate.")
    notes: Optional[str] = Field(None, description="Optional textual notes.")

class mark_rest_day(BaseModel):
    """Mark a specific date as a rest day."""
    date: str = Field(description="The date to mark as a rest day in 'YYYY-MM-DD' format.")

class set_goal(BaseModel):
    """Set a specific goal for the user."""
    name: str = Field(description="The name of the goal to set. Must be one of: daily_skips, weekly_skips, weekly_workouts, daily_calories, weekly_calories, weekly_duration, skip_rate_goal")
    value: float = Field(description="The value to set the goal to.")

TOOL_SCHEMAS = [get_workouts, get_workout_details, get_streaks, get_goals, get_chart_data, create_workout, mark_rest_day, set_goal]

WRITE_TOOLS = ("create_workout", "mark_rest_day", "set_goal")

# Single source of truth for the model ids offered to users. Ids are passed straight to the
# provider. Verified against each provider's model docs on 2026-12-19.
AVAILABLE_MODELS = {
    "claude": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
    "chatgpt": ["gpt-6.2-sol", "gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-luna"],
    "gemini": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.1-pro-preview", "gemini-3-flash-preview"],
    "groq": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "openai/gpt-oss-120b", "openai/gpt-oss-20b", "minimaxai/minimax-m2.7", "qwen/qwen3.8-27b"],
    "grok": ["grok-4.7", "grok-4.6", "grok-4.5", "grok-4.3"],
}

DEFAULT_MODELS = {
    "claude": "claude-sonnet-5-5",
    "chatgpt": "gpt-6.2-sol",
    "gemini": "gemini-3.8-flash",
    "groq": "llama-3.3-70b-versatile",
    "grok": "grok-4.7",
}

def resolve_model(provider: str, model: Optional[str]) -> str:
    """Returns the chosen model id, or the provider default if it is empty or no longer offered
    (for example an id stored from an older version of the list)."""
    if model and model in AVAILABLE_MODELS.get(provider, []):
        return model
    return DEFAULT_MODELS[provider]

def get_llm(user: UserProfile):
    """Instantiates the correct Langchain Chat Model based on user's provider and selected model."""
    provider = user.ai_provider
    api_key = user.api_key

    if not provider or not provider.strip():
        raise ValueError("AI provider is not configured for the user profile.")
    if not api_key or not api_key.strip():
        raise ValueError("API key is not configured for the user profile.")

    provider_lower = provider.lower().strip()
    if provider_lower not in DEFAULT_MODELS:
        raise ValueError(f"Unsupported AI provider: {provider}")
    model_name = resolve_model(provider_lower, user.ai_model)

    if provider_lower == "claude":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=model_name, anthropic_api_key=api_key, temperature=0)
    if provider_lower == "chatgpt":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=model_name, openai_api_key=api_key, temperature=0)
    if provider_lower == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model_name, google_api_key=api_key, temperature=0)
    if provider_lower == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(model=model_name, api_key=api_key, temperature=0)
    from langchain_xai import ChatXAI
    return ChatXAI(model=model_name, xai_api_key=api_key, temperature=0)

def extract_text_from_content(content: Any) -> str:
    """Extracts a plain string from Langchain message content (which may be a str or list of dicts/strings)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts = []
        for block in content:
            if isinstance(block, str):
                text_parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
                elif "text" in block:
                    text_parts.append(str(block["text"]))
        return "".join(text_parts)
    if isinstance(content, dict):
        return content.get("text", str(content))
    return str(content) if content is not None else ""

async def generate_conversation_title(message: str, user: Optional[UserProfile] = None) -> str:
    """Generates a title for a new conversation based on the first message."""
    if not user or not user.api_key or not user.ai_provider:
        return "New Chat"
    try:
        llm = get_llm(user)
        messages = [
            SystemMessage(content=TITLES_SYSTEM_PROMPT),
            HumanMessage(content=message)
        ]
        response = await llm.ainvoke(messages)
        title = extract_text_from_content(response.content).strip()
        return title or "New Chat"
    except Exception as e:
        logger.error(f"Error generating title: {type(e).__name__}")
        return "New Chat"

async def get_or_create_conversation(message: str, user: UserProfile, conversation_id: Optional[str], db: Session, title: str = "") -> Conversation:
    """Finds an existing conversation or creates a new one, generating a title if necessary."""
    if conversation_id:
        conversation = db.query(Conversation).filter(
            Conversation.id == conversation_id,
            Conversation.user_sync_token == user.sync_token
        ).first()
        if not conversation:
            raise ValueError("Conversation not found or unauthorized")
    else:
        conversation = Conversation()
        conversation.user_sync_token = user.sync_token
        db.add(conversation)
        
        if not title:
            conversation.title = await generate_conversation_title(message, user=user)
        else:
            conversation.title = title
        db.commit()
        
    return conversation

def load_chat_history_for_langchain(conversation: Conversation, db: Session) -> List[Any]:
    """Loads a conversation's messages from the database and formats them for the Langchain model.

    Tool results are paired to tool calls by the stored tool call id; older rows without ids are
    paired by name within the preceding model turn, so repeated calls to one tool still match.
    """
    messages = []
    db_messages = db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conversation.id).order_by(ConversationMessage.created_at, ConversationMessage.id).all()

    unmatched = []  # [(id, name)] of calls in the latest model turn still awaiting a result

    token = conversation.user_sync_token
    for msg in db_messages:
        content = scrub(msg.content, token) or ""
        if msg.role == "user":
            messages.append(HumanMessage(content=content))
        elif msg.role == "model":
            if msg.tool_calls:
                lc_tool_calls = []
                unmatched = []
                for idx, tc in enumerate(msg.tool_calls):
                    tc_id = tc.get("id") or f"call_{msg.id}_{idx}"
                    unmatched.append((tc_id, tc["name"]))
                    lc_tool_calls.append({
                        "name": tc["name"],
                        "args": scrub(tc.get("args", {}), token),
                        "id": tc_id,
                        "type": "tool_call"
                    })
                messages.append(AIMessage(content=content, tool_calls=lc_tool_calls))
            else:
                messages.append(AIMessage(content=content))
        elif msg.role in ("tool", "function"):
            for idx, tr in enumerate(msg.tool_results or []):
                tc_id = tr.get("tool_call_id")
                if tc_id:
                    unmatched = [u for u in unmatched if u[0] != tc_id]
                else:
                    match = next((u for u in unmatched if u[1] == tr["name"]), None)
                    if match:
                        unmatched.remove(match)
                        tc_id = match[0]
                    else:
                        tc_id = f"call_fallback_{msg.id}_{idx}"
                messages.append(ToolMessage(
                    content=json.dumps(scrub(tr["response"], token)),
                    name=tr["name"],
                    tool_call_id=tc_id
                ))
    return messages

def apply_tool_decisions(conversation: Conversation, db: Session, decisions: List[Dict[str, Any]]) -> None:
    """Rewrites stored pending write-tool results to approved/rejected, by tool_call_id."""
    by_id = {d["tool_call_id"]: bool(d["approved"]) for d in decisions}
    if not by_id:
        return
    rows = db.query(ConversationMessage).filter(
        ConversationMessage.conversation_id == conversation.id,
        ConversationMessage.role.in_(("tool", "function")),
    ).all()
    for row in rows:
        results = row.tool_results or []
        changed = False
        updated = []
        for tr in results:
            resp = tr.get("response")
            if tr.get("tool_call_id") in by_id and isinstance(resp, dict) and resp.get("status") == "pending_approval":
                tr = {**tr, "response": {**resp, "status": "approved" if by_id[tr["tool_call_id"]] else "rejected"}}
                changed = True
            updated.append(tr)
        if changed:
            row.tool_results = updated  # reassign so SQLAlchemy sees the JSON change
    db.commit()

def save_conversation_message(conversation_id: str, role: str, db: Session, content: Any = None, tool_calls: list = None, tool_results: list = None) -> ConversationMessage:
    """Helper to save a message to the database."""
    if content is not None and not isinstance(content, str):
        content = extract_text_from_content(content)
        
    msg = ConversationMessage(
        conversation_id=conversation_id, 
        role=role, 
        content=content,
        tool_calls=tool_calls,
        tool_results=tool_results
    )
    db.add(msg)
    db.commit()
    return msg

async def execute_agent_tool(tool_name: str, args: Dict[str, Any], user: UserProfile, tz: Optional[str] = None):
    """Executes a single requested tool and returns the result.

    Write tools do not change anything server-side: the result is a pending-approval preview that
    the app applies locally once the user approves it.
    """
    import inspect

    logger.info("Executing Agent tool", extra={"tool_name": tool_name, "user_id": user.id})

    tool_mapping = {
        "get_workouts": fn.get_workouts,
        "get_workout_details": fn.get_workout_details,
        "get_streaks": fn.get_streaks,
        "get_goals": fn.get_goals,
        "get_chart_data": fn.get_chart_data,
        "create_workout": fn.create_workout,
        "mark_rest_day": fn.mark_rest_day,
        "set_goal": fn.set_goal,
    }

    func = tool_mapping.get(tool_name)
    if not func:
        return {"error": f"Unknown function: {tool_name}"}

    args_dict = dict(args)
    args_dict["user_sync_token"] = user.sync_token
    args_dict["tz"] = tz

    # Filter args_dict to only include arguments that match the target function's signature
    sig = inspect.signature(func)
    filtered_args = {k: v for k, v in args_dict.items() if k in sig.parameters}

    result = await asyncio.to_thread(func, **filtered_args)
    if tool_name in WRITE_TOOLS and "error" not in result:
        result = {"status": "pending_approval", **result}
    return result

def friendly_error(e: Exception) -> str:
    """Maps provider/internal exceptions to a message that is safe to show the user."""
    text = f"{type(e).__name__} {e}".lower()
    if isinstance(e, ValueError) and "not configured" in str(e).lower():
        return str(e)
    if any(k in text for k in ("401", "403", "authentication", "invalid api key", "invalid x-api-key", "api key not valid", "permission", "unauthorized", "incorrect api key")):
        return "The AI provider rejected your API key. Check it in Models & API Keys."
    if any(k in text for k in ("429", "rate limit", "ratelimit", "quota", "insufficient", "credit", "billing", "resource_exhausted")):
        return "The AI provider reported a rate limit or quota problem. Check your provider account and try again later."
    if any(k in text for k in ("404", "not found", "model_not_found", "does not exist", "no longer available")):
        return "The selected AI model is not available. Pick another model in Models & API Keys."
    if any(k in text for k in ("timeout", "timed out", "connection", "unavailable", "overloaded", "503", "502", "500")):
        return "Could not reach the AI provider. Please try again."
    return "Something went wrong while generating a response. Please try again."

def _local_now(tz: Optional[str]) -> datetime:
    try:
        return datetime.now(ZoneInfo(tz)) if tz else datetime.now(ZoneInfo("UTC"))
    except Exception:
        return datetime.now(ZoneInfo("UTC"))

async def ask_agent(message: str, user: UserProfile, conversation: Conversation, db: Session = None, continue_conversation: bool = False, tool_decisions: Optional[List[Dict[str, Any]]] = None, tz: Optional[str] = None):
    """
    Sends a message to the AI agent configured in the user profile using Langchain.
    Yields structured event dicts; the route serializes them (e.g. to SSE).
    """
    logger.info("Starting up Agent interaction", extra={"conversation_id": conversation.id, "user_id": user.id, "continue": continue_conversation})

    llm = get_llm(user)
    model_with_tools = llm.bind_tools(TOOL_SCHEMAS)

    messages = []

    if db:
        if tool_decisions:
            apply_tool_decisions(conversation, db, tool_decisions)
        messages = load_chat_history_for_langchain(conversation, db)
        if not continue_conversation:
            save_conversation_message(conversation.id, "user", db, content=message)

    if not continue_conversation:
        messages.append(HumanMessage(content=message))

    system_message = SystemMessage(
        content=SYSTEM_PROMPT.format(now=_local_now(tz).strftime("%Y-%m-%d %H:%M:%S"))
    )

    while True:
        logger.info("Sending request to Langchain Chat Model", extra={"context_length": len(messages), "conversation_id": conversation.id})
        yield {"type": "status", "message": f"Sending request to {user.ai_provider}..."}

        # Invoke Langchain model with system prompt as the first message with automatic retry for tool argument generation failures
        max_retries = 2
        for attempt in range(max_retries + 1):
            try:
                response = await model_with_tools.ainvoke([system_message] + messages)
                break
            except Exception as e:
                err_msg = str(e)
                is_recoverable_tool_error = (
                    "tool_use_failed" in err_msg
                    or "Failed to parse tool call arguments" in err_msg
                    or "tool call validation failed" in err_msg
                )
                if attempt < max_retries and is_recoverable_tool_error:
                    logger.warning(
                        f"Tool call generation failed (attempt {attempt + 1}/{max_retries + 1}), retrying..."
                    )
                    await asyncio.sleep(0.5)
                    continue
                raise

        if not response.tool_calls:
            text_content = extract_text_from_content(response.content)
            logger.info("Received final text response from Agent", extra={"conversation_id": conversation.id})

            if db:
                save_conversation_message(conversation.id, "model", db, content=text_content)

            yield {"type": "final_response", "text": text_content}
            return

        logger.info("Received tool calls from Agent", extra={"conversation_id": conversation.id, "num_calls": len(response.tool_calls)})

        if db:
            tool_calls_data = [{"id": tc["id"], "name": tc["name"], "args": scrub(tc["args"], user.sync_token)} for tc in response.tool_calls]
            save_conversation_message(conversation.id, "model", db, tool_calls=tool_calls_data)

        # Append AIMessage with its tool_calls to context history
        messages.append(response)

        tool_results_data = []

        for tc in response.tool_calls:
            yield {"type": "tool_call", "tool": tc["name"], "tool_call_id": tc["id"], "args": scrub(tc["args"], user.sync_token)}

            result = scrub(await execute_agent_tool(tc["name"], tc["args"], user, tz), user.sync_token)

            yield {"type": "tool_result", "tool": tc["name"], "tool_call_id": tc["id"], "result": result}

            # Construct a ToolMessage for Langchain
            messages.append(ToolMessage(
                content=json.dumps(result),
                name=tc["name"],
                tool_call_id=tc["id"]
            ))
            tool_results_data.append({"tool_call_id": tc["id"], "name": tc["name"], "response": result})

        if db:
            save_conversation_message(conversation.id, "function", db, tool_results=tool_results_data)

        # If any write tools were called, finish the request here so the client can handle approval
        if any(tc["name"] in WRITE_TOOLS for tc in response.tool_calls):
            logger.info("Closing Agent stream after writing operations", extra={"conversation_id": conversation.id})
            yield {"type": "close"}
            return
