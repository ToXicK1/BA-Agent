from typing import Any

from app.agents.base import Problem, Specialist, TaskContext
from app.schemas.records import ProcessModel
from app.services import bpmn


class BusinessProcess(Specialist):
    key = "business_process"

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        problems = []
        for p in output.processes:
            model = ProcessModel.model_validate(p.model.model_dump() if hasattr(p.model, "model_dump") else p.model)
            if p.update_code and not model.nodes:
                continue  # text-only update
            problems += [Problem(f"{p.title}: {issue}") for issue in bpmn.check(model)]
        return problems
