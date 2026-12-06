import asyncio
import io
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import pillow_heif
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from src.domains.assignments.models.assignment import Assignment, AssignmentStatus
from src.domains.assignments.repositories.assignment_repository import AssignmentRepository
from src.domains.assignments.repositories.ports import AssignmentRepositoryPort
from src.domains.engineers.models.engineer import Engineer
from src.domains.engineers.repositories.engineer_repository import EngineerRepository
from src.domains.engineers.repositories.ports import EngineerRepositoryPort
from src.domains.issues.models.issue import ISSUE_TYPE_MAP, Issue, IssueStatus, IssueType
from src.domains.issues.policy import assert_can_resolve, assert_can_transition_status
from src.domains.issues.repositories.issue_repository import IssueRepository
from src.domains.issues.repositories.ports import IssueRepositoryPort
from src.domains.issues.status_machine import assert_transition
from src.domains.resolution.models.resolution import Resolution
from src.domains.resolution.repositories.ports import ResolutionRepositoryPort
from src.domains.resolution.repositories.resolution_repository import ResolutionRepository
from src.domains.users.models.user import User
from src.domains.users.repositories.ports import UserRepositoryPort
from src.domains.users.repositories.user_repository import UserRepository
from src.domains.wards.geofencing import get_ward_from_coords
from src.domains.wards.repositories.ports import WardRepositoryPort
from src.domains.wards.repositories.ward_repository import WardRepository
from src.shared.errors import (
    BadRequestError,
    ConflictError,
    CorruptedImageError,
    ForbiddenError,
    ImageTooLargeError,
    InvalidImageError,
    IssueNotFound,
)
from src.shared.uploads import MAX_IMAGE_PIXELS, MAX_UPLOAD_BYTES, UPLOAD_CONTENT_TYPES

pillow_heif.register_heif_opener()

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = set(UPLOAD_CONTENT_TYPES)


class IssueService:
    def __init__(
        self,
        db: AsyncSession,
        *,
        issue_repo: IssueRepositoryPort | None = None,
        ward_repo: WardRepositoryPort | None = None,
        engineer_repo: EngineerRepositoryPort | None = None,
        resolution_repo: ResolutionRepositoryPort | None = None,
        assignment_repo: AssignmentRepositoryPort | None = None,
        user_repo: UserRepositoryPort | None = None,
    ):
        self.db = db
        self.issue_repo: IssueRepositoryPort = issue_repo or IssueRepository(db)
        self.ward_repo: WardRepositoryPort = ward_repo or WardRepository(db)
        self.engineer_repo: EngineerRepositoryPort = engineer_repo or EngineerRepository(db)
        self.resolution_repo: ResolutionRepositoryPort = resolution_repo or ResolutionRepository(db)
        self.assignment_repo: AssignmentRepositoryPort = assignment_repo or AssignmentRepository(db)
        self.user_repo: UserRepositoryPort = user_repo or UserRepository(db)

    def validate_image(self, filename: str, content: bytes) -> None:
        ext = filename.split(".")[-1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise InvalidImageError(f"Invalid file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}")

        if len(content) > MAX_UPLOAD_BYTES:
            raise ImageTooLargeError()

        try:
            image = Image.open(io.BytesIO(content))
        except Image.DecompressionBombError:
            # Pillow's own 178 MP hard stop, for images far past ours. It is
            # a size refusal, not corruption — say so, rather than handing
            # back "corrupted or unreadable" for a perfectly valid file.
            raise ImageTooLargeError(f"Image dimensions exceed {MAX_IMAGE_PIXELS // 1_000_000} megapixels.")
        except Exception:
            raise CorruptedImageError()

        # The byte ceiling does not bound the *decode*: a small, heavily
        # compressed file can declare tens of millions of pixels, and turning
        # it into an RGB buffer costs ~3 bytes each (48 MP -> ~144 MB) before
        # a single pixel of inference runs. Checked on the header, so the
        # expensive decode never starts for an image we are about to refuse.
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise ImageTooLargeError(f"Image dimensions exceed {MAX_IMAGE_PIXELS // 1_000_000} megapixels.")

        try:
            image.verify()
        except Exception:
            raise CorruptedImageError()

    async def create_issue(
        self,
        image_url: str,
        latitude: float,
        longitude: float,
        reporter_id: int,
        classification: dict,
        description: str = "",
    ) -> Issue:
        label = classification["label"]
        confidence = classification["confidence"]
        model_used = classification.get("model")
        probabilities = classification.get("probabilities")
        prediction_id = classification.get("prediction_id")

        # The DB enum, the keyword gate (see core/gate.py CIVIC_LABELS) and the
        # model's civic output all share the same three categories. Anything
        # else - notably the model's `non_civic` reject class - is not a
        # category at all, so it must never be coerced into one silently: the
        # issue is still stored under a valid enum value but is forced to
        # human review rather than being presented as a confident pothole.
        issue_type = ISSUE_TYPE_MAP.get(label)
        unknown_label = issue_type is None
        if unknown_label:
            issue_type = IssueType.pothole

        severity = 1
        review_required = unknown_label or confidence < 0.7
        if label == "pothole":
            severity = 4 if confidence > 0.8 else 3
        elif label == "garbage":
            severity = 3
        elif label == "debris":
            severity = 5 if confidence > 0.8 else 3

        wards = await self.ward_repo.list_all()
        ward = get_ward_from_coords(latitude, longitude, wards)
        if not ward:
            ward = wards[0] if wards else None

        if ward is None:
            # No ward covers this location and none exists to fall back to.
            # ``get_ward_from_coords`` already degrades to the nearest ward
            # centroid, so reaching here means the ward table is empty — the
            # deployment has not been seeded with wards. The old code wrote
            # ``ward_id=1`` in this case, which points at no row and tripped
            # ``fk_issues_ward_id_wards`` as an opaque 500 on the report-submit
            # flow. Fail with the actual cause instead of inventing a key.
            raise BadRequestError(
                "No ward is configured for this location. An administrator must "
                "set up wards before reports can be submitted."
            )

        issue = Issue(
            issue_type=issue_type,
            confidence=confidence,
            severity=severity,
            status=IssueStatus.reported,
            latitude=latitude,
            longitude=longitude,
            description=description,
            image_url=image_url,
            review_required=review_required,
            model_used=model_used,
            probabilities=probabilities,
            prediction_id=prediction_id,
            ward_id=ward.id,
            reporter_id=reporter_id,
        )
        return await self.issue_repo.create(issue)

    async def assign_engineer(self, issue: Issue) -> Engineer | None:
        engineers = await self.engineer_repo.get_by_ward(issue.ward_id)
        if not engineers:
            return None

        engineer = min(engineers, key=lambda e: e.current_workload)
        if engineer.current_workload < engineer.max_workload:
            await self.engineer_repo.increment_workload(engineer.id)

            assignment = Assignment(
                issue_id=issue.id,
                engineer_id=engineer.id,
                status=AssignmentStatus.pending,
                sla_deadline=datetime.now(timezone.utc) + timedelta(hours=48),
            )
            await self.assignment_repo.create(assignment)

            # Auto-assignment advances a freshly reported issue. A repeated
            # auto-assign on an already assigned issue is a no-op, not a
            # lifecycle step.
            if issue.status != IssueStatus.assigned:
                assert_transition(issue.status, IssueStatus.assigned)
                issue.status = IssueStatus.assigned
            await self.issue_repo.commit()

            return engineer
        return None

    async def assign_issue_to_engineer(self, issue: Issue, engineer_id: int) -> Engineer:
        engineer = await self.engineer_repo.get(engineer_id)
        if not engineer:
            from src.shared.errors import BadRequestError

            raise BadRequestError("Engineer not found.")
        if not engineer.is_available:
            from src.shared.errors import BadRequestError

            raise BadRequestError("Engineer is not available.")
        if engineer.current_workload >= engineer.max_workload:
            from src.shared.errors import BadRequestError

            raise BadRequestError("Engineer is at maximum workload.")

        existing = await self.assignment_repo.get_by_issue(issue.id)
        if existing:
            # Supersede, don't accumulate. The old code decremented the
            # outgoing engineer's workload and then *also* inserted a second
            # Assignment row, leaving the issue assigned to two people at
            # once: dashboard counts doubled, workload drifted down for one
            # engineer and up for another, and once a second row existed
            # `get_by_issue`'s `scalar_one_or_none()` started raising
            # `MultipleResultsFound` — a permanent 500 on every subsequent
            # read or reassignment of that issue.
            if existing.engineer_id is not None and existing.engineer_id != engineer.id:
                # `engineer_id` is NULLable (SET NULL on profile removal), so
                # a superseded assignment may no longer name anyone.
                outgoing = await self.engineer_repo.get(existing.engineer_id)
                if outgoing is not None and outgoing.current_workload > 0:
                    outgoing.current_workload -= 1
            await self.assignment_repo.delete_by_issue(issue.id)

        engineer.current_workload += 1

        assignment = Assignment(
            issue_id=issue.id,
            engineer_id=engineer.id,
            status=AssignmentStatus.pending,
            sla_deadline=datetime.now(timezone.utc) + timedelta(hours=48),
        )
        self.db.add(assignment)

        # Changing the assignee on an already assigned issue does not change
        # its lifecycle state. Any other status would be a real transition, so
        # validate it against the graph before touching workload or rows.
        if issue.status != IssueStatus.assigned:
            assert_transition(issue.status, IssueStatus.assigned)
            issue.status = IssueStatus.assigned
        # One transaction for the whole supersede: the workload deltas, the
        # delete of the outgoing assignment and the insert of the new one. The
        # repository helpers this used to call each committed on its own, so a
        # failure part-way through (for example between deleting the old
        # assignment and inserting the new one) left the issue unassigned while
        # one engineer's workload had already been decremented and another's
        # incremented — a roster count that stayed wrong forever. Flushing once
        # at the end makes the supersede atomic: either the issue moves to the
        # new engineer wholesale, or nothing changes at all.
        await self.db.commit()
        await self.db.refresh(assignment)

        return engineer

    async def get_engineer_name(self, user_id: int) -> str | None:
        user = await self.user_repo.get(user_id)
        return user.full_name if user else None

    async def get_issue(self, issue_id: int) -> Issue:
        issue = await self.issue_repo.get(issue_id)
        if not issue:
            raise IssueNotFound()
        return issue

    async def delete_issue(self, issue: Issue) -> None:
        """Delete ``issue`` together with every row that references it.

        `resolutions.issue_id` and `assignments.issue_id` are plain FKs with
        no `ON DELETE` clause, so `db.delete(issue)` on an issue that has been
        assigned or resolved hit a foreign-key violation and came back as a
        500 — the two most common cases, since assignment and resolution are
        the normal lifecycle. This clears the dependents first; the model-level
        `ondelete` added alongside this method makes the DB enforce the same
        order for anyone who reaches around the service.
        """
        from sqlalchemy import delete as sa_delete

        from src.domains.resolution.models.resolution import Resolution

        issue_id = issue.id
        await self.assignment_repo.delete_by_issue(issue_id)
        await self.db.execute(sa_delete(Resolution).where(Resolution.issue_id == issue_id))
        await self.db.delete(issue)
        await self.db.commit()

    async def list_issues(
        self,
        skip: int = 0,
        limit: int = 20,
        *,
        status: str | None = None,
        issue_type: str | None = None,
        severity: int | None = None,
        ward_id: int | None = None,
        search: str = "",
        sort: str = "created_at",
        order: str = "desc",
    ) -> tuple[list[Issue], int]:
        issues = await self.issue_repo.list_filtered(
            skip=skip,
            limit=limit,
            sort=sort,
            order=order,
            status=status,
            issue_type=issue_type,
            severity=severity,
            ward_id=ward_id,
            search=search,
        )
        total = await self.issue_repo.count_filtered(
            status=status,
            issue_type=issue_type,
            severity=severity,
            ward_id=ward_id,
            search=search,
        )
        return issues, total

    async def list_review_queue(
        self,
        skip: int = 0,
        limit: int = 20,
        *,
        issue_type: str | None = None,
        severity: int | None = None,
        sort: str = "created_at",
        order: str = "desc",
    ) -> tuple[list[Issue], int]:
        issues = await self.issue_repo.list_review_queue(
            skip=skip, limit=limit, issue_type=issue_type, severity=severity, sort=sort, order=order
        )
        total = await self.issue_repo.count_review_queue(issue_type=issue_type, severity=severity)
        return issues, total

    async def get_assignment_map(self, issue_ids: list[int]) -> dict[int, dict[str, Any]]:
        """Batch-load the latest assignee (engineer + user) per issue."""
        return await self.assignment_repo.latest_by_issue_ids(issue_ids)

    async def review_issue(
        self,
        issue_id: int,
        action: str,
        new_type: str | None,
        *,
        labeled_by: int | None = None,
    ) -> Issue | None:
        """Apply an admin review decision.

        Returns the updated issue, or ``None`` when ``action == "reject"`` — in
        which case the issue (and its dependents) have been deleted. Type
        validation lives here so the endpoint stays a thin HTTP shell.

        Every decision is also ground truth for the served model: the label is
        written back to the matching MongoDB prediction via ``prediction_id``
        (best-effort, after the database change commits).
        """
        issue = await self.issue_repo.get(issue_id)
        if not issue:
            raise IssueNotFound()

        prediction_id = issue.prediction_id

        if action == "reject":
            await self.delete_issue(issue)
            # A rejected issue is, by definition, not one of the civic
            # categories; the model's non_civic class is the correct label.
            await self._record_ml_feedback(prediction_id, "non_civic", labeled_by)
            return None

        if action == "change_type":
            if not new_type or new_type not in ISSUE_TYPE_MAP:
                raise ForbiddenError(f"Invalid type. Must be one of: {', '.join(ISSUE_TYPE_MAP.keys())}")
            issue.issue_type = ISSUE_TYPE_MAP[new_type]

        issue.review_required = False
        await self.issue_repo.commit()
        await self.db.refresh(issue)
        await self._record_ml_feedback(prediction_id, issue.issue_type.value, labeled_by)
        return issue

    @staticmethod
    async def _record_ml_feedback(
        prediction_id: str | None,
        actual_label: str,
        labeled_by: int | None,
    ) -> None:
        """Best-effort human-label write-back; never blocks or fails review."""
        if not prediction_id:
            return
        try:
            from src.ml.inference.feedback import record_actual_label

            await asyncio.to_thread(record_actual_label, prediction_id, actual_label, labeled_by)
        except Exception:  # noqa: BLE001 - feedback must not fail the review
            logger.warning("ML feedback write skipped for prediction %s", prediction_id)

    async def update_status(self, issue_id: int, status: str, actor: User) -> Issue:
        """Apply a caller-initiated status change.

        Two independent gates, both mandatory: who may touch this issue, and
        whether the requested step exists in the lifecycle. ``actor`` is
        required; internal lifecycle writes (assignment, resolution) assert
        their own transitions in this service rather than calling this method.
        """
        target = IssueStatus(status)
        issue = await self.get_issue(issue_id)
        await assert_can_transition_status(
            issue=issue,
            target=target,
            actor=actor,
            assignment_repo=self.assignment_repo,
        )
        assert_transition(issue.status, target)
        if target is IssueStatus.resolved:
            # Resolution is not a bare status flag: it must carry the assigned
            # engineer's proof photo and be committed with the status change.
            # The generic PATCH route has neither, so even an admin cannot
            # create a resolved issue with no Resolution row behind it. Keep
            # this after lookup/permission/edge checks so a bad id still 404s
            # and an unauthorised caller still 403s.
            raise ConflictError(
                "Resolution requires an assigned engineer and proof photo; use the resolution endpoint."
            )
        updated = await self.issue_repo.update_status(issue_id, target)
        if not updated:
            raise IssueNotFound()
        return updated

    async def check_resolution_permission(self, issue_id: int, engineer_id: int) -> None:
        """Public preflight so HTTP callers can reject before writing an image."""
        issue = await self.get_issue(issue_id)
        await assert_can_resolve(
            issue=issue,
            engineer_id=engineer_id,
            assignment_repo=self.assignment_repo,
            resolution_repo=self.resolution_repo,
        )

    async def create_resolution(
        self,
        issue_id: int,
        engineer_id: int,
        after_image_url: str,
        notes: str = "",
    ) -> Resolution:
        """Record a resolution and move its issue to ``resolved`` atomically.

        The previous implementation committed the resolution first and the
        status second, so a failure between them left a resolved issue with no
        proof photo (or a photo with an issue still marked in progress).
        """
        issue = await self.get_issue(issue_id)
        await assert_can_resolve(
            issue=issue,
            engineer_id=engineer_id,
            assignment_repo=self.assignment_repo,
            resolution_repo=self.resolution_repo,
        )
        resolution = Resolution(
            issue_id=issue_id,
            engineer_id=engineer_id,
            before_image_url=issue.image_url,
            after_image_url=after_image_url,
            notes=notes,
        )
        self.db.add(resolution)
        issue.status = IssueStatus.resolved
        issue.resolved_at = datetime.now(timezone.utc)
        await self.db.commit()
        await self.db.refresh(resolution)
        return resolution

    async def get_dashboard_stats(self) -> dict:
        total = await self.issue_repo.count()
        by_status = await self.issue_repo.count_by_status()
        by_type = await self.issue_repo.count_by_type()
        by_ward = await self.issue_repo.count_by_ward()
        recent = await self.issue_repo.get_recent(days=30)

        return {
            "total_issues": total,
            "by_status": by_status,
            "by_type": by_type,
            "by_ward": by_ward,
            "recent_count": len(recent),
        }

    async def get_heatmap_data(self) -> list[dict]:
        return await self.issue_repo.get_heatmap_points()
