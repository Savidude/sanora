from typing import Literal
from enum import Enum
from pydantic import BaseModel, Field, field_validator, model_validator


class LlmModel(str, Enum):
    """Enum for supported LLM models"""

    OPENAI_GPT_OSS_20B = "openai.gpt-oss-20b-1:0"
    OPENAI_GPT_OSS_120B = "openai.gpt-oss-120b-1:0"
    AMAZON_NOVA_2_LITE = "eu.amazon.nova-2-lite-v1:0"
    # Called through the Anthropic API, not Bedrock.
    ANTHROPIC_CLAUDE_HAIKU_5_5 = "claude-haiku-5-5"


class TutorModel(BaseModel):
    """Model for the tutor agent"""

    model: LlmModel
    max_tokens: int = 256


class State(BaseModel):
    """Current state of the story"""

    event: str
    user_action: str


class StateEvaluatorOutput(BaseModel):
    """Output of the state evaluator"""

    user_decision_match: bool


class NameMapping(BaseModel):
    """One word of a character's name and the name that replaces it."""

    original: str = Field(
        description="One word of a name exactly as the story spells it, e.g. 'Lisa' or 'Park'."
    )
    # Required, and asked before the new name, so the model decides this for every name.
    also_english_word: bool = Field(
        description=(
            "True if the original is also an ordinary English word, such as Will, Grace, "
            "May or Hope. Such names are never replaced."
        )
    )
    localized: str = Field(
        description="The single word that replaces it in the target language, e.g. 'Liisa'."
    )


class NameLocalizerOutput(BaseModel):
    """Output of the name localizer: the name words to replace."""

    names: list[NameMapping] = Field(
        description="One entry per name word to replace. Leave out anything to keep as it is."
    )


class FallbackNudgeOutput(BaseModel):
    """Structured story text for a non-advancing fallback nudge."""

    narration: str = Field(
        description=(
            "One or two short sentences, at most 25 words in total, showing why "
            "the user's idea does not work out in this scene."
        )
    )
    question: str = Field(
        description=(
            "One short question, at most 12 words, with one verb and no extra "
            "clauses. Do not repeat the narration."
        )
    )


class NudgeDraft(BaseModel):
    """A nudge that the learner has not seen, waiting for or rejected by the check."""

    narration: str
    question: str
    attempt: int
    # Why the check rejected this draft; empty until then.
    problem: str = ""

    @property
    def text(self) -> str:
        """Return the nudge as the learner would read it."""
        return f"{self.narration} {self.question}".strip()


class NudgeCheckOutput(BaseModel):
    """Whether a nudge fits the rest of the story."""

    # Comes before the verdict so the model names the problem before deciding.
    problem: str = Field(
        description="One short sentence naming the problem, or an empty string."
    )
    is_valid: bool


class FallbackForcedOutput(BaseModel):
    """Structured story text after a forced story decision."""

    acknowledgement: str
    continuation: str


class FallbackContext(BaseModel):
    """Context describing how the fallback facilitator should respond."""

    mode: Literal["nudge", "forced"]
    forced_action: str | None


class Expression(BaseModel):
    """Word or phrase given to the user in Finnish and English"""

    finnish: str = Field(min_length=1)
    english: str = Field(min_length=1)

    @field_validator("finnish", "english")
    @classmethod
    def validate_text(cls, value: str) -> str:
        """Reject empty or whitespace-only correction values."""
        value = value.strip()
        if not value:
            raise ValueError("correction text must not be blank")
        return value


class ErrorDetails(BaseModel):
    """Details of the error"""

    user_mistake: str = Field(min_length=1)
    corrections: list[Expression] = Field(min_length=1)
    explanation: str = Field(min_length=1)

    @field_validator("user_mistake", "explanation")
    @classmethod
    def validate_text(cls, value: str) -> str:
        """Reject empty or whitespace-only error details."""
        value = value.strip()
        if not value:
            raise ValueError("error detail text must not be blank")
        return value


class Review(BaseModel):
    """Review of the user response.

    A correct response has a `translation_en`; one with mistakes has
    `error_details` instead.
    """

    translation_en: str | None
    feedback: str | None = Field(min_length=1)
    error_details: ErrorDetails | None
    message_en: str = Field(min_length=1)
    # The whole message in correct Finnish, read aloud when the learner listens
    # to the finished story. `error_details` only has the mistaken sentences.
    corrected_message: str = Field(min_length=1)

    @field_validator("message_en", "corrected_message")
    @classmethod
    def validate_whole_message(cls, value: str) -> str:
        """Reject a blank version of the learner's message."""
        value = value.strip()
        if not value:
            raise ValueError("the whole message must not be blank")
        return value

    @property
    def is_correct(self) -> bool:
        """Whether the reviewer found no mistakes."""
        return self.error_details is None

    @model_validator(mode="after")
    def validate_consistency(self):
        """Require the fields that go with a correct or a mistaken response."""
        if self.feedback is None or not self.feedback.strip():
            raise ValueError("feedback must not be blank")

        if self.is_correct:
            if self.translation_en is None or not self.translation_en.strip():
                raise ValueError("correct reviews require a non-blank translation_en")
            return self

        if self.translation_en is not None:
            raise ValueError("reviews with error_details cannot contain translation_en")
        return self


class SeverityOutput(BaseModel):
    """How serious the mistakes in the learner's message are."""

    # Comes before the score so the model judges the message before deciding.
    reason: str = Field(
        description="One short sentence on what a reader would or would not understand."
    )
    severity: int = Field(ge=1, le=5)


class RelatednessOutput(BaseModel):
    """Whether the learner's message responds to the story."""

    # Comes first so the model judges the message before deciding.
    reason: str = Field(
        description="One short sentence on how the message does or does not respond."
    )
    is_related: bool


class Translation(BaseModel):
    """Output of the translator: the story message in plain Finnish."""

    translation: str = Field(min_length=1)


# How a word's English is shown: a gloss when the learner taps the word, or
# help under the word straight away, for words that are hard for a beginner.
AnnotationKind = Literal["gloss", "help"]


class WordAnnotation(BaseModel):
    """The English the annotator gives a Finnish word, or words read together."""

    # One word or a few neighbouring words, as they appear in the Finnish message.
    phrase: str = Field(min_length=1)
    # Its meaning in this message, such as "you read" for "luet" or "I have"
    # for "minulla on".
    english: str = Field(min_length=1)
    kind: AnnotationKind


class AnnotatorOutput(BaseModel):
    """Output of the annotator"""

    annotations: list[WordAnnotation]
    hints: list[Expression] = Field(min_length=3, max_length=5)

    @field_validator("hints")
    @classmethod
    def validate_hints(cls, value: list[Expression]) -> list[Expression]:
        """Require each Finnish hint to contain exactly one word."""
        if any(len(hint.finnish.split()) != 1 for hint in value):
            raise ValueError("each Finnish hint must contain exactly one word")
        return value


class Span(BaseModel):
    """An annotation placed in the Finnish message: `message[start:end]`."""

    start: int
    end: int
    english: str
    kind: AnnotationKind


class Annotation(BaseModel):
    """The help shown with the latest story message.

    Empty when the annotator failed, in which case the message is shown plain.
    """

    spans: list[Span]
    hints: list[Expression]
