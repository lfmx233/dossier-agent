"""Child process for the kill/resume test.

The first model call writes a marker and then sleeps. The parent kills this
process with taskkill /F while it is inside that call, leaving the draft step
in the running state.
"""

import os
import time
from pathlib import Path

from dossier_agent.agent.runner import AgentRunner
from dossier_agent.llm.client import LLMResponse

DB = Path(os.environ["DOSSIER_TEST_DB"])
MARKER = Path(os.environ["DOSSIER_TEST_MARKER"])

CHUNK_TEXT = (
    "LangGraph stores checkpoints in SQLite and resumes a run from the latest checkpoint. "
    "Temporal replays event history instead."
)


class SlowClient:
    available = True

    class Config:
        model = "fake-model"

    config = Config()

    def chat(self, messages, *, temperature=0.0, max_tokens=1024, json_mode=False):
        MARKER.write_text("draft-started", encoding="utf-8")
        time.sleep(30)
        import json

        payload = {
            "answer": "LangGraph 把检查点写入 SQLite，并从最近的检查点恢复运行。",
            "claims": [
                {
                    "text": "LangGraph 用 SQLite 保存检查点并从中恢复。",
                    "covers": [0],
                    "citations": [{"chunk_id": "c-000", "quote": CHUNK_TEXT}],
                }
            ],
            "missing": [],
        }
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model="fake-model",
            prompt_tokens=100,
            completion_tokens=20,
        )


if __name__ == "__main__":
    AgentRunner(
        db_path=DB,
        client=SlowClient(),
        search_query="LangGraph checkpoint persistence",
        use_rerank=False,
    ).start("LangGraph 如何保存和恢复状态？")
