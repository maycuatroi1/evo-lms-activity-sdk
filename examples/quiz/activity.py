"""Multiple-choice quiz: a complete EVO LMS activity service.

The instructor writes the questions in the activity's config (``config_schema``). At launch the
service sends the questions to the frontend bundle without their answers; the bundle sends back
the learner's choices to ``POST /submit`` as ``{"answers": [index or null, ...]}``, and the service
marks them. The answer key never leaves the service, so the bundle cannot be used to cheat.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from typing import Any

from evo_lms_activity_sdk import (
    AbstractActivity,
    ActivityContext,
    ContractError,
    Grade,
    JsonSchema,
    LaunchState,
    Submission,
    SubmitResult,
)

# Used when the instructor saved no questions, so a fresh activity can still be tried.
SAMPLE_QUESTIONS: list[dict[str, Any]] = [
    {"prompt": "2 + 3 = ?", "choices": ["4", "5", "6"], "answer": 1},
    {"prompt": "Thủ đô của Việt Nam là?", "choices": ["Hà Nội", "Huế", "Đà Nẵng"], "answer": 0},
    {"prompt": "Which word is a verb?", "choices": ["quickly", "table", "run"], "answer": 2},
]


class Quiz(AbstractActivity):
    supports_score = True

    def config_schema(self) -> JsonSchema:
        # manifest.json carries the same schema: `evo-activity config-schema` prints it and
        # `evo-activity check` fails when the two differ.
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "title": "Câu hỏi",
                    "minItems": 1,
                    "maxItems": 50,
                    "items": {
                        "type": "object",
                        "properties": {
                            "prompt": {"type": "string", "title": "Câu hỏi", "minLength": 1},
                            "choices": {
                                "type": "array",
                                "title": "Lựa chọn",
                                "items": {"type": "string", "minLength": 1},
                                "minItems": 2,
                                "maxItems": 6,
                            },
                            "answer": {"type": "integer", "title": "Đáp án đúng (từ 0)", "minimum": 0},
                        },
                        "required": ["prompt", "choices", "answer"],
                        "additionalProperties": False,
                    },
                },
                "show_feedback": {"type": "boolean", "title": "Cho học viên xem số câu đúng", "default": True},
            },
            "additionalProperties": False,
        }

    def on_launch(self, context: ActivityContext) -> LaunchState:
        questions = _questions(context)
        return LaunchState(
            state={
                "questions": [{"prompt": q["prompt"], "choices": q["choices"]} for q in questions],
                "answers": [None] * len(questions),
            }
        )

    def on_submit(self, submission: Submission, context: ActivityContext) -> SubmitResult:
        questions = _questions(context)
        answers = _answers(submission, questions)
        answered = sum(a is not None for a in answers)
        return SubmitResult(
            progress=answered * 100 // len(questions),
            completed=answered == len(questions),
            state={
                "questions": [{"prompt": q["prompt"], "choices": q["choices"]} for q in questions],
                "answers": answers,
            },
        )

    def grade(self, submission: Submission, context: ActivityContext) -> Grade:
        # Runs only once on_submit said the submission is complete.
        questions = _questions(context)
        answers = _answers(submission, questions)
        correct = sum(a == q["answer"] for a, q in zip(answers, questions))
        max_score = context.activity.max_score or Decimal(10)
        score = (max_score * correct / len(questions)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        show = context.activity.config.get("show_feedback", True) is not False
        return Grade(score=score, feedback=f"{correct}/{len(questions)} câu đúng" if show else None)


def _questions(context: ActivityContext) -> list[dict[str, Any]]:
    """The instructor's questions, or the sample set when there are none or they are broken."""
    questions = context.activity.config.get("questions")
    if not isinstance(questions, list) or not questions:
        return SAMPLE_QUESTIONS
    for q in questions:
        choices = q.get("choices") if isinstance(q, dict) else None
        if not (
            isinstance(q.get("prompt"), str)
            and isinstance(choices, list)
            and len(choices) >= 2
            and isinstance(q.get("answer"), int)
            and 0 <= q["answer"] < len(choices)
        ):
            return SAMPLE_QUESTIONS
    return questions


def _answers(submission: Submission, questions: list[dict[str, Any]]) -> list[int | None]:
    """``payload.answers``, checked against payload_schema and the number of choices."""
    answers = submission.payload.get("answers")
    if not isinstance(answers, list) or len(answers) != len(questions):
        # Answered to the bundle as 400 invalid_request.
        raise ContractError("invalid_request", f"payload.answers must list {len(questions)} items")
    for index, (answer, question) in enumerate(zip(answers, questions)):
        if answer is None:
            continue
        if isinstance(answer, bool) or not isinstance(answer, int):
            raise ContractError("invalid_request", f"payload.answers[{index}] must be an integer or null")
        if not 0 <= answer < len(question["choices"]):
            raise ContractError("invalid_request", f"payload.answers[{index}] is not a choice")
    return answers
