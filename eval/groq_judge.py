import asyncio
import json
import re
import time

from pydantic import BaseModel
from deepeval.models import DeepEvalBaseLLM
from langchain_groq import ChatGroq


MINUTE_LIMIT_WORDS = ("per minute", "(tpm)", "(rpm)")
DAY_LIMIT_WORDS = ("per day", "(tpd)", "(rpd)")
MAX_WAITS = 8


def seconds_to_wait(error):
    # A short per-minute Groq limit clears in a few seconds, so we wait and try again.
    # A per-day limit (or any other error) returns None, so it still reaches
    # run_deepeval.py and stops the run politely.
    text = str(error).lower()
    if "429" not in text and "rate limit" not in text:
        return None
    if any(word in text for word in DAY_LIMIT_WORDS):
        return None
    if not any(word in text for word in MINUTE_LIMIT_WORDS):
        return None

    match = re.search(r"try again in (?:(\d+)m)?\s*([\d.]+)(ms|s)", text)
    if not match:
        return 15
    minutes = int(match.group(1) or 0)
    number = float(match.group(2))
    seconds = number / 1000 if match.group(3) == "ms" else number
    return minutes * 60 + seconds + 1


def invoke_with_wait(model, prompt):
    for attempt in range(MAX_WAITS + 1):
        try:
            return model.invoke(prompt)
        except Exception as error:
            wait = seconds_to_wait(error)
            if wait is None or attempt == MAX_WAITS:
                raise
            print(f"Groq per-minute limit. Waiting {wait:.0f} seconds, then trying again...")
            time.sleep(wait)


async def ainvoke_with_wait(model, prompt):
    for attempt in range(MAX_WAITS + 1):
        try:
            return await model.ainvoke(prompt)
        except Exception as error:
            wait = seconds_to_wait(error)
            if wait is None or attempt == MAX_WAITS:
                raise
            print(f"Groq per-minute limit. Waiting {wait:.0f} seconds, then trying again...")
            await asyncio.sleep(wait)


def read_json_from_text(text):
    # Models sometimes wrap the JSON in ```json fences or add words around it.
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    return json.loads(text)


def schema_prompt(prompt, schema):
    return (
        prompt
        + "\n\nReturn ONLY one valid JSON object that follows this JSON schema. "
        + "Do not add any words before or after the JSON and do not use markdown.\n"
        + json.dumps(schema.model_json_schema())
    )


class GroqJudge(DeepEvalBaseLLM):
    def __init__(self, api_key, model_name="openai/gpt-oss-20b", tries=3):
        self.api_key = api_key
        self.model_name = model_name
        self.tries = tries

    def load_model(self):
        return ChatGroq(model=self.model_name, api_key=self.api_key, temperature=0)

    def generate(self, prompt: str, schema: type[BaseModel] | None = None):
        model = self.load_model()
        if not schema:
            return invoke_with_wait(model, prompt).content
        full_prompt = schema_prompt(prompt, schema)
        for attempt in range(self.tries):
            text = invoke_with_wait(model, full_prompt).content
            try:
                return schema.model_validate(read_json_from_text(text))
            except ValueError:
                # Bad JSON from the model: try again. A daily Groq limit error is NOT caught here,
                # so it still reaches run_deepeval.py and stops the run politely.
                if attempt == self.tries - 1:
                    raise

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None):
        model = self.load_model()
        if not schema:
            response = await ainvoke_with_wait(model, prompt)
            return response.content
        full_prompt = schema_prompt(prompt, schema)
        for attempt in range(self.tries):
            response = await ainvoke_with_wait(model, full_prompt)
            try:
                return schema.model_validate(read_json_from_text(response.content))
            except ValueError:
                if attempt == self.tries - 1:
                    raise

    def get_model_name(self):
        return self.model_name