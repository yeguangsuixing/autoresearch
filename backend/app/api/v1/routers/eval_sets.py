"""评测集与基准管理（/eval-sets*、/benchmarks*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)

router = APIRouter()


class EvalSetBody(BaseModel):
    name: str | None = None
    description: str | None = None
    kind: str | None = None
    tags: Any = None
    items: Any = None


class BenchmarkBody(BaseModel):
    eval_set_id: int | None = None
    name: str | None = None
    description: str | None = None
    metric: str | None = None
    baseline_value: Any = None
    target_value: Any = None
    higher_is_better: bool | None = None
    notes: str | None = None


# ---------- 评测集与基准管理 ----------


@router.get("/eval-sets")
def list_eval_sets(
    q: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户的评测集列表（含用例数、基准数与标签）。"""
    from app.services import eval_sets as eval_svc

    return {"items": eval_svc.list_eval_sets(db, user, q=q)}


@router.post("/eval-sets")
def create_eval_set(body: EvalSetBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.create_eval_set(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.eval_set_dto(db, row, detail=True)


@router.get("/eval-sets/{eval_set_id}")
def get_eval_set(eval_set_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc._owned_eval_set(db, user, eval_set_id)
    return eval_svc.eval_set_dto(db, row, detail=True)


@router.put("/eval-sets/{eval_set_id}")
def update_eval_set(eval_set_id: int, body: EvalSetBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.update_eval_set(db, user, eval_set_id, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.eval_set_dto(db, row, detail=True)


@router.delete("/eval-sets/{eval_set_id}")
def delete_eval_set(eval_set_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    eval_svc.delete_eval_set(db, user, eval_set_id)
    db.commit()
    return {"ok": True, "id": eval_set_id}


@router.get("/benchmarks")
def list_benchmarks(
    eval_set_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services import eval_sets as eval_svc

    return {"items": [eval_svc.benchmark_dto(b) for b in eval_svc.list_benchmarks(db, user.id, eval_set_id=eval_set_id)]}


@router.post("/benchmarks")
def create_benchmark(body: BenchmarkBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.create_benchmark(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.benchmark_dto(row)


@router.put("/benchmarks/{benchmark_id}")
def update_benchmark(benchmark_id: int, body: BenchmarkBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.update_benchmark(db, user, benchmark_id, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.benchmark_dto(row)


@router.delete("/benchmarks/{benchmark_id}")
def delete_benchmark(benchmark_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    eval_svc.delete_benchmark(db, user, benchmark_id)
    db.commit()
    return {"ok": True, "id": benchmark_id}
