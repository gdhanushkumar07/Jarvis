from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ExtractedListing(BaseModel):
    title: str
    company: str
    location: str | None = None
    is_remote: bool = False
    employment_type: Literal[
        "internship", "full_time", "part_time", "contract", "unknown"
    ] = "unknown"
    stipend_text: str | None = None
    deadline_text: str | None = None
    required_skills: list[str] = Field(default_factory=list, max_length=25)
    eligibility_notes: list[str] = Field(default_factory=list, max_length=8)
    apply_url: str | None = None


class FitAssessment(BaseModel):
    qualifies: Literal["yes", "partial", "no"]
    fit_score: int = Field(ge=0, le=100)
    reasons_for: list[str] = Field(default_factory=list, max_length=4)
    reasons_against: list[str] = Field(default_factory=list, max_length=4)
    missing_skills: list[str] = Field(default_factory=list, max_length=8)
    eligibility_flags: list[str] = Field(default_factory=list, max_length=6)
    suggested_action: Literal["apply", "review", "skip"]
    confidence: Literal["low", "medium", "high"]

    @model_validator(mode="after")
    def explain_fit(self):
        if self.qualifies != "no" and not (self.reasons_for and self.reasons_against):
            raise ValueError("Provide both supporting reasons and reservations")
        return self


class ResumeSelection(BaseModel):
    summary_line: str = Field(max_length=220)
    project_ids: list[str] = Field(max_length=4)
    bullet_ids: list[str] = Field(max_length=10)
    skills_to_emphasise: list[str] = Field(default_factory=list, max_length=10)


class FactCheckResult(BaseModel):
    unsupported_claims: list[str] = Field(default_factory=list)
    verdict: Literal["supported", "has_unsupported_claims"]
