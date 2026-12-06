from fastapi import APIRouter, Depends

from src.domains.users.deps import get_current_active_user

router = APIRouter(prefix="/ml", tags=["ML"])


@router.get("/info")
async def ml_info():
    # Public on purpose: this is a documented operator health check and the
    # authenticated settings page reads it before a user may have any other
    # permission. It exposes only model type/metadata, never storage paths or
    # credentials.
    from src.ml.inference.predict import get_model_info

    return get_model_info()


@router.get("/ab-test/stats")
async def ab_test_stats(_user=Depends(get_current_active_user)):
    from src.ml.inference.ab_testing import get_ab_tester

    return get_ab_tester().get_stats()


@router.get("/registry/versions")
async def model_registry_versions(_user=Depends(get_current_active_user)):
    from src.ml.registry import get_model_registry

    return get_model_registry().list_versions()


@router.get("/registry/production")
async def model_registry_production(_user=Depends(get_current_active_user)):
    from src.ml.registry import get_model_registry

    model = get_model_registry().get_production_model()
    if not model:
        return {"detail": "No production model found"}
    return model


@router.get("/registry/compare")
async def model_registry_compare(_user=Depends(get_current_active_user)):
    from src.ml.registry import get_model_registry

    result = get_model_registry().compare_versions()
    if not result:
        return {"detail": "No models to compare"}
    return result
