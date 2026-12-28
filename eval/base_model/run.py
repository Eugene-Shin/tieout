"""OpenRouter로 후보 모델에 문항을 보내고 응답을 그대로 저장한다. 채점은 grade.py가 한다.

    uv run python -m eval.base_model.run              # 예상 비용만 보여 준다. 호출하지 않는다
    uv run python -m eval.base_model.run --smoke      # 모델마다 2문항으로 출력 형식을 확인한다
    uv run python -m eval.base_model.run --execute    # 50문항을 3번씩 보낸다

키는 환경 변수 OPENROUTER_API_KEY로만 받는다.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import Any

import httpx
import yaml
from pydantic import BaseModel, ConfigDict

from eval.base_model.grade import grade
from eval.base_model.questions import Question, load_questions

ROOT = Path(__file__).resolve().parents[2]
MODELS_FILE = Path(__file__).with_name("models.yaml")
RESULTS = ROOT / "data" / "eval" / "base_model"
URL = "https://openrouter.ai/api/v1/chat/completions"

SMOKE_IDS = ("M01", "C01")
MAX_TOKENS = 16_000
MAX_ATTEMPTS = 4
WORKERS = 4

SYSTEM_PROMPT = (
    "너는 상장사 공시의 숫자 불일치를 검토하는 도구의 일부다. 주어진 표와 규칙만 근거로 답한다. "
    "표에 없는 행이나 숫자를 만들지 않는다. "
    "답은 요구한 형식의 JSON 객체 하나만 출력하고 다른 말을 붙이지 않는다."
)


class RunError(Exception):
    """호출을 계속할 수 없다."""


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    id: str
    provider: str
    input_price: float
    output_price: float


def load_models() -> tuple[Model, ...]:
    return tuple(Model.model_validate(entry) for entry in yaml.safe_load(MODELS_FILE.read_text()))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--reasoning", choices=("high", "none"), default="high")
    parser.add_argument("--budget", type=float, default=1.0, help="넘기 전에 멈추는 비용(달러)")
    args = parser.parse_args(argv)

    questions = load_questions()
    repeats = args.repeats
    if args.smoke:
        questions = tuple(question for question in questions if question.id in SMOKE_IDS)
        repeats = 1
    models = load_models()
    limit = sum(worst_cost(model, questions, repeats) for model in models)
    calls = len(models) * len(questions) * repeats
    print(f"호출 {calls}번, 최대 비용 {limit:.2f}달러 (출력을 모두 {MAX_TOKENS:,}토큰까지 쓴 경우)")
    if not (args.smoke or args.execute):
        print("호출하지 않았다. --smoke로 형식을 확인한 뒤 --execute로 실행한다.")
        return 0
    api_key = os.environ.get("OPENROUTER_API_KEY", "")
    if not api_key:
        print("오류: 환경 변수 OPENROUTER_API_KEY가 없다", file=sys.stderr)
        return 2

    folder = RESULTS / ("smoke" if args.smoke else f"reasoning-{args.reasoning}")
    budget = Budget(args.budget, spent=sum(_saved_costs(models)))
    try:
        with httpx.Client(timeout=httpx.Timeout(600, connect=15)) as http:
            # 한도에 닿아 멈춰도 두 모델이 같은 회차까지 답하도록 회차마다 번갈아 부른다.
            for repeat in range(1, repeats + 1):
                for model in models:
                    caller = Caller(http, api_key, model, args.reasoning, budget)
                    run_model(caller, questions, repeat, folder / f"{model.name}.jsonl")
    except RunError as error:
        print(f"오류: {error}", file=sys.stderr)
        return 2
    print(f"지금까지 쓴 비용 {budget.spent:.4f}달러")
    return _report_smoke(folder, models, questions) if args.smoke else 0


def worst_cost(model: Model, questions: Sequence[Question], repeats: int) -> float:
    """글자 하나를 토큰 하나로 넉넉히 잡은 상한."""
    prompt = sum(len(SYSTEM_PROMPT) + len(question.prompt) for question in questions)
    output = MAX_TOKENS * len(questions)
    return repeats * (prompt * model.input_price + output * model.output_price) / 1e6


def request_body(model: Model, question: Question, reasoning: str) -> dict[str, Any]:
    return {
        "model": model.id,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question.prompt},
        ],
        "max_tokens": MAX_TOKENS,
        "reasoning": {"effort": reasoning},
        # 업체를 하나로 고정한다. 다른 업체로 넘어가면 정밀도가 달라져 비교가 흐려진다.
        "provider": {
            "only": [model.provider],
            "allow_fallbacks": False,
            "require_parameters": True,
        },
        "usage": {"include": True},
    }


def cost(model: Model, usage: Mapping[str, Any]) -> float:
    """OpenRouter가 알려 준 비용. 없으면 토큰 수로 계산한다."""
    if usage.get("cost") is not None:
        return float(usage["cost"])
    tokens_in, tokens_out = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    return float(tokens_in * model.input_price + tokens_out * model.output_price) / 1e6


def _saved_costs(models: Sequence[Model]) -> Iterator[float]:
    """형식 확인과 이전 실행에 쓴 비용도 같은 한도에서 센다."""
    for model in models:
        for path in RESULTS.glob(f"*/{model.name}.jsonl"):
            yield from (cost(model, row["usage"]) for row in read_results(path))


class Budget:
    """실제로 쓴 비용에 진행 중인 호출의 최대 비용을 더해도 한도를 넘지 않게 한다."""

    def __init__(self, limit: float, spent: float = 0.0) -> None:
        self.spent = spent
        self._limit = limit
        self._reserved = 0.0
        self._lock = Lock()

    def reserve(self, amount: float) -> None:
        with self._lock:
            if self.spent + self._reserved + amount > self._limit:
                raise RunError(f"비용 한도 {self._limit:.2f}달러 (지금까지 {self.spent:.4f}달러)")
            self._reserved += amount

    def settle(self, reserved: float, actual: float) -> None:
        with self._lock:
            self._reserved -= reserved
            self.spent += actual


class Caller:
    def __init__(
        self,
        http: httpx.Client,
        api_key: str,
        model: Model,
        reasoning: str,
        budget: Budget,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._model = model
        self._reasoning = reasoning
        self._budget = budget
        self._sleep = sleep

    def ask(self, question: Question) -> dict[str, Any]:
        reserved = worst_cost(self._model, [question], 1)
        self._budget.reserve(reserved)
        actual = 0.0
        try:
            answer = self._ask(question)
            actual = cost(self._model, answer["usage"])
        finally:
            self._budget.settle(reserved, actual)
        return answer

    def _ask(self, question: Question) -> dict[str, Any]:
        problem = ""
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                self._sleep(5.0 * 2**attempt)
            started = time.monotonic()
            try:
                response = self._http.post(
                    URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json=request_body(self._model, question, self._reasoning),
                )
            except httpx.TransportError as error:
                problem = type(error).__name__
                continue
            if response.status_code == 429 or response.status_code >= 500:
                problem = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                raise RunError(
                    f"{self._model.id}: HTTP {response.status_code} {response.text[:300]}"
                )
            body = response.json()
            if not body.get("choices"):
                # 업체 쪽 오류는 HTTP 200에 error만 담겨 오기도 한다.
                problem = str(body.get("error", "choices가 없는 응답"))[:300]
                continue
            choice = body["choices"][0]
            return {
                "model": body.get("model"),
                "provider": body.get("provider"),
                "content": choice["message"].get("content") or "",
                "finish_reason": choice.get("finish_reason"),
                "usage": body.get("usage", {}),
                "seconds": round(time.monotonic() - started, 1),
            }
        raise RunError(f"{self._model.id} {question.id}: {MAX_ATTEMPTS}번 실패 ({problem})")


def run_model(caller: Caller, questions: Sequence[Question], repeat: int, path: Path) -> None:
    """이미 저장된 응답은 다시 부르지 않는다. 중간에 멈춰도 이어서 할 수 있다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {row["id"] for row in read_results(path) if row["repeat"] == repeat}
    todo = [question for question in questions if question.id not in done]
    lock = Lock()

    def work(question: Question) -> None:
        answer = caller.ask(question)
        line = json.dumps({"id": question.id, "repeat": repeat, **answer}, ensure_ascii=False)
        with lock, path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")

    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(work, question) for question in todo]
        try:
            for future in futures:
                future.result()
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise
    print(f"{path.stem} {repeat}회차: 새 응답 {len(todo)}개, 저장된 응답 {len(done)}개")


def read_results(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _report_smoke(folder: Path, models: Sequence[Model], questions: Sequence[Question]) -> int:
    by_id = {question.id: question for question in questions}
    broken = 0
    for model in models:
        for row in read_results(folder / f"{model.name}.jsonl"):
            result = grade(by_id[row["id"]], row["content"])
            broken += not result.well_formed
            state = "형식 맞음" if result.well_formed else "형식 틀림"
            usage = row["usage"]
            print(
                f"{model.name} {row['id']}: {state}, {row['provider']}, {row['finish_reason']}, "
                f"출력 {usage.get('completion_tokens')}토큰, {usage.get('cost')}달러"
            )
            if not result.well_formed:
                print(f"  {row['content'][:300]!r}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
