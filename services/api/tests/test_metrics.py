"""Observabilidade (ADR-071): `GET /metrics` no formato do Prometheus.

As métricas são agregadas e não podem carregar dado pessoal: a rota entra pelo modelo
(`/api/v1/goals/{goal_id}`), nunca pelo caminho com o id, e nada do corpo ou do usuário
vira rótulo. Com `METRICS_TOKEN`, a rota pede o token.
"""

# ruff: noqa: F811  (as fixtures ana, use e two_people vêm de test_ai_coach e test_ai_tools)
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core import metrics
from app.core.config import Settings
from app.main import create_app
from tests.test_ai_coach import (  # noqa: F401  (fixtures)
    ana,
    ask,
    conversation,
    fixed_clock,
    text,
    tool_use,
    use,
)
from tests.test_ai_tools import two_people  # noqa: F401  (fixture)
from tests.test_analytics import ok


def sample(name: str, **labels: str) -> float:
    return metrics.REGISTRY.get_sample_value(name, labels) or 0.0


def requests_total(route: str, status: str, method: str = "GET") -> float:
    return sample("evofit_http_requests_total", method=method, route=route, status=status)


def test_metrics_are_exposed_in_prometheus_format(client: TestClient) -> None:
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "evofit_app_info" in response.text
    assert "evofit_http_requests_total" in response.text


def test_each_request_is_counted_by_route_and_status(client: TestClient) -> None:
    before = requests_total("/api/v1/health", "200")
    duration_before = sample(
        "evofit_http_request_duration_seconds_count", method="GET", route="/api/v1/health"
    )

    client.get("/api/v1/health")
    client.get("/api/v1/health")

    assert requests_total("/api/v1/health", "200") == before + 2
    assert (
        sample("evofit_http_request_duration_seconds_count", method="GET", route="/api/v1/health")
        == duration_before + 2
    )


def test_the_route_label_is_the_template_never_the_id(client: TestClient) -> None:
    goal_id = str(uuid.uuid4())
    before = requests_total("/api/v1/goals/{goal_id}", "401")

    assert client.get(f"/api/v1/goals/{goal_id}").status_code == 401

    assert requests_total("/api/v1/goals/{goal_id}", "401") == before + 1
    assert goal_id not in client.get("/metrics").text


def test_unknown_paths_share_one_label(client: TestClient) -> None:
    before = requests_total(metrics.UNMATCHED, "404")

    client.get(f"/nao-existe/{uuid.uuid4()}")
    client.get("/outra/rota/qualquer")

    assert requests_total(metrics.UNMATCHED, "404") == before + 2
    assert "/nao-existe" not in client.get("/metrics").text


def test_no_personal_data_reaches_the_metrics(client: TestClient) -> None:
    email = "privacidade.metricas@exemplo.com"
    client.post("/api/v1/auth/login", json={"email": email, "password": "senha errada qualquer"})

    body = client.get("/metrics").text
    assert email not in body
    assert "senha errada" not in body
    assert requests_total("/api/v1/auth/login", "401", method="POST") >= 1


def test_metrics_token_is_required_when_configured(db: Session) -> None:
    app = create_app(Settings(metrics_token="token-das-metricas-0123456789"))
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 401
        wrong = {"Authorization": "Bearer outro"}
        assert client.get("/metrics", headers=wrong).status_code == 401
        right = {"Authorization": "Bearer token-das-metricas-0123456789"}
        assert client.get("/metrics", headers=right).status_code == 200


def test_metrics_can_be_turned_off(db: Session) -> None:
    app = create_app(Settings(metrics_enabled=False))
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 404


def test_metrics_route_is_not_part_of_the_public_contract(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert "/metrics" not in paths


def test_ai_answers_tools_and_tokens_are_measured(client: TestClient, ana: dict, use) -> None:
    answers = sample("evofit_ai_answers_total", outcome="ok")
    calls = sample("evofit_ai_tool_calls_total", tool="get_workout_history", ok="true")
    tokens_in = sample("evofit_ai_tokens_total", direction="entrada")
    tokens_out = sample("evofit_ai_tokens_total", direction="saida")

    use(
        tool_use(("get_workout_history", {"limit": 1})),
        text("Você ainda não tem treinos registrados."),
    )
    ok(ask(client, ana, conversation(client, ana)))

    assert sample("evofit_ai_answers_total", outcome="ok") == answers + 1
    assert sample("evofit_ai_tool_calls_total", tool="get_workout_history", ok="true") == calls + 1
    # tool_use() gasta 100 + 20 tokens e text() 150 + 40 (tests/test_ai_coach.py).
    assert sample("evofit_ai_tokens_total", direction="entrada") == tokens_in + 250
    assert sample("evofit_ai_tokens_total", direction="saida") == tokens_out + 60


def test_a_tool_name_invented_by_the_model_does_not_create_a_new_series(
    client: TestClient, ana: dict, use
) -> None:
    before = sample("evofit_ai_tool_calls_total", tool="desconhecida", ok="false")

    use(tool_use(("ferramenta_que_nao_existe", {})), text("Não consegui consultar."))
    ok(ask(client, ana, conversation(client, ana)))

    assert sample("evofit_ai_tool_calls_total", tool="desconhecida", ok="false") == before + 1
    assert "ferramenta_que_nao_existe" not in client.get("/metrics").text


def test_failed_ai_answers_are_counted_as_errors(client: TestClient, ana: dict, use) -> None:
    before = sample("evofit_ai_answers_total", outcome="erro")

    use(text("   "))  # resposta vazia: saída inválida do modelo
    response = ask(client, ana, conversation(client, ana))

    assert response.status_code >= 400
    assert sample("evofit_ai_answers_total", outcome="erro") == before + 1


def test_exercise_photos_share_one_label(client: TestClient) -> None:
    route = "/api/v1/media/exercises/{path}"
    before = requests_total(route, "404")

    client.get("/api/v1/media/exercises/nao-existe/0.jpg")

    assert requests_total(route, "404") == before + 1
