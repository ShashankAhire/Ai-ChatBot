import os
from typing import Literal, Union

from fastapi import FastAPI, HTTPException
from openai import APIConnectionError, APIStatusError, OpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel, Field, field_validator, model_validator

# Read deployment settings from the environment, with beginner-friendly defaults.
MODEL_NAME = os.getenv("MODEL_NAME", "qwen2.5:0.5b")
BOT_NAME = os.getenv("BOT_NAME", "Shanks Bot")
MAX_HISTORY_MESSAGES = 8
MAX_HISTORY_CHARS = 2000
MAX_REPLY_TOKENS = 256
DEFAULT_SYSTEM_PROMPT = (
    "You are {bot_name}, an AI assistant created by Shashank Ahire, a Cloud Platform Engineer. "
    "You provide a friendly, general-purpose chat interface for testing a language model "
    "hosted on Shashank's own server. Respond naturally and clearly to the user's requests. "
    "You are an AI, not Shashank; do not claim to be him. If asked who created you, "
    "say that Shashank Ahire created you. Be honest when you are unsure."
)
SYSTEM_PROMPT = os.getenv("SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT.format(bot_name=BOT_NAME))

# Ollama ignores this placeholder key but the OpenAI SDK requires a value.
client = OpenAI(
    base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"),
    api_key=os.getenv("OLLAMA_API_KEY", "ollama"),
    timeout=120.0,
)

app = FastAPI(title="Shanks Bot API")


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=MAX_HISTORY_CHARS)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, content: str) -> str:
        # Reject messages that contain spaces but no actual text.
        if not content.strip():
            raise ValueError("Message content cannot be blank.")
        return content


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def last_message_is_from_user(self) -> "ChatRequest":
        if self.messages[-1].role != "user":
            raise ValueError("The last message must be from the user.")
        return self


class ChatResponse(BaseModel):
    reply: str


def build_messages(history: list[ChatMessage]) -> list[ChatCompletionMessageParam]:
    # Keep only recent turns so each model request stays small.
    recent_messages: list[ChatMessage] = []
    total_chars = 0
    for message in reversed(history[-MAX_HISTORY_MESSAGES:]):
        if total_chars + len(message.content) > MAX_HISTORY_CHARS:
            break
        recent_messages.append(message)
        total_chars += len(message.content)
    recent_messages.reverse()

    messages: list[ChatCompletionMessageParam] = [
        {"role": "system", "content": SYSTEM_PROMPT}
    ]
    messages.extend(
        {"role": message.role, "content": message.content}
        for message in recent_messages
    )
    return messages


@app.get("/api/health")
def health() -> dict[str, Union[str, bool]]:
    # Report active branding and model settings without loading the model.
    return {"ok": True, "model": MODEL_NAME, "bot_name": BOT_NAME}


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    # Send the bounded conversation to Ollama using the OpenAI SDK.
    try:
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=build_messages(request.messages),
            max_tokens=MAX_REPLY_TOKENS,
        )
    except APIConnectionError as error:
        raise HTTPException(
            status_code=503,
            detail="Could not connect to Ollama. Check that its local service is running.",
        ) from error
    except APIStatusError as error:
        raise HTTPException(
            status_code=502,
            detail=f"The model server returned HTTP {error.status_code}.",
        ) from error

    reply = response.choices[0].message.content
    if not reply or not reply.strip():
        raise HTTPException(status_code=502, detail="The model returned an empty reply.")

    return ChatResponse(reply=reply.strip())
