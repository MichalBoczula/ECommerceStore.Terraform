"""Run from the initialized ECommerceStore.Terraform DEV root. Python 3.10+.
Reads the active remote state, rebuilds inputs and plans. --apply requires an interactive confirmation.
A saved Terraform plan is sensitive. Keep it private and delete it after use.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

SUB = "fcbf086b-8ce4-4ca5-a3d7-0c56489e25f6"
RG = "rg-ecommercestore-dev"
EXPECTED = {
    "schemaVersion": 1,
    "apiCommit": "0c345ace0c257454a613627d4018fa87bec190d3",
    "livedocsCommit": "ce5a8a496a674e58240a498485290c964c051cb9",
    "livedocsImage": "docker.io/mb0101/ecommerce-store-livedocs@sha256:5d43375f2d12132e8d45f8f53fb1f04079e43afcdf3a2094eaf1a604d0209f9f",
    "manifestSha256": "a1604608968b188b086dda2cf9b67ef98fe09e9d0c7377b16294afdfeca15df7",
    "embeddingProfile": "6eea45bf7f87a13107b31974fc9aa981547998305bbc271f6a22616adf2468ec",
    "searchEndpoint": "https://srch-ecommercestore-knowledge-mb261024.search.windows.net",
    "snapshotId": "v1-838bfd35950d4a1a1a0b",
    "corpusHash": "16c0964b86a6bb308a75da32332326c4b334426e48d7eb0483f1cb1948efb323",
    "indexedChunks": 3923,
    "sourceDocuments": 2304,
}
COMMIT = EXPECTED["apiCommit"]
SNAPSHOT = EXPECTED["snapshotId"]
IMAGE = None
RELEASE = {
    "app_images": {
        "livedocs": "docker.io/mb0101/ecommerce-store-livedocs@sha256:5d43375f2d12132e8d45f8f53fb1f04079e43afcdf3a2094eaf1a604d0209f9f"
    },
    "knowledge_runtime_mode": "azure",
    "knowledge_search_index": "knowledge-v1",
    "knowledge_embedding_revision": "1",
    "knowledge_models": {
        "endpoint": "https://oai-ai-meeting-assistant-dev.openai.azure.com/openai/v1",
        "chat_deployment": "gpt-6-luna",
        "embedding_deployment": "text-embedding-3-large",
        "embedding_dimensions": 1536,
    },
}
SECRET = {
    "payments_stripe_secret_key": ("payments", "stripe-api-key"),
    "payments_stripe_webhook_secret": ("payments", "stripe-webhook-secret"),
    "knowledge_api_key": ("knowledge_api", "knowledge-api-key"),
    "knowledge_openai_api_key": ("knowledge_api", "knowledge-openai-key"),
    "ba_api_key": ("ba", "ba-api-key"),
    "ba_mongodb_uri": ("ba", "ba-database-uri"),
    "ba_jira_api_token": ("ba", "ba-jira-token"),
    "qa_api_key": ("qa", "qa-api-key"),
    "qa_mongodb_uri": ("qa", "qa-mongodb-uri"),
    "qa_e2e_github_token": ("qa", "qa-e2e-github-token"),
    "agent_orchestrator_mongodb_uri": ("agent_orchestrator_api", "ao-mongodb-uri"),
    "agent_orchestrator_github_read_token": ("worker", "github-read-token"),
    "agent_orchestrator_langsmith_api_key": ("worker", "langsmith-api-key"),
    "agent_orchestrator_qa_api_key": ("worker", "qa-api-key"),
    "mcp_checkout_identity_key": ("mcp", "mcp-checkout-identity-key"),
    "dockerhub_token": ("products", "dockerhub-token"),
}
SENSITIVE = set(SECRET) | {
    "pact_publisher_token_sha256",
    "sql_admin_password",
    "mongo_admin_password",
}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def execute(*args, env=None):
    process = subprocess.run(args, check=False, capture_output=True, env=env)
    if process.returncode:
        # Never echo provider messages, which can include credentials.
        names = sorted(set(re.findall(rb"var\.([a-z0-9_]+)", process.stderr)))
        print("Sprawdz zmienne:", ", ".join(n.decode() for n in names) or "-")
        require(
            False,
            "Blad: "
            + " ".join(args[:2])
            + ". Sprawdz az login, terraform init i dostep do DEV.",
        )
    return process.stdout


def container(a):
    return a["template"][0]["container"][0]


def settings(a):
    return {
        e["name"]: e.get("value")
        for e in container(a).get("env", [])
        if not e.get("secret_name")
    }


def recover(state):
    rows = {
        (r["type"], r["name"], i.get("index_key")): i["attributes"]
        for r in state["resources"]
        if r["mode"] == "managed" and not r.get("module")
        for i in r["instances"]
        if not i.get("deposed")
    }
    rg = rows["azurerm_resource_group", "store", None]
    require(
        rg["id"].lower() == f"/subscriptions/{SUB}/resourcegroups/{RG}",
        "Niewlasciwy stan DEV.",
    )
    apps = {
        k: a
        for (t, n, k), a in rows.items()
        if (t, n) == ("azurerm_container_app", "app")
    }
    require(
        {
            "products",
            "payments",
            "web",
            "users",
            "livedocs",
            "pact",
            "pact_web",
            "knowledge_api",
            "knowledge_web",
            "bff",
            "orders",
            "ba",
            "qa",
            "agent_orchestrator_api",
            "agent_orchestrator_web",
            "mcp",
        }
        <= apps.keys(),
        "Brakuje aplikacji DEV. Przerwano.",
    )
    require("ba_agent" not in apps, "Wykryto inny tryb BA. Sprawdz konfiguracje.")
    for app in apps.values():
        require(
            app["id"]
            .lower()
            .startswith(rg["id"].lower() + "/providers/microsoft.app/containerapps/"),
            "Aplikacja poza DEV.",
        )
    images = {k: container(a)["image"] for k, a in apps.items()}
    require(
        images["livedocs"] == RELEASE["app_images"]["livedocs"],
        "Inna wersja LiveDocs w stanie. Zweryfikuj wydanie.",
    )
    require(
        all(
            re.fullmatch(r"docker.io/[a-z0-9._/-]+@sha256:[a-f0-9]{64}", v)
            for v in images.values()
        ),
        "Nieznany format obrazu.",
    )
    sql = rows["azurerm_mssql_server", "products", None]
    mongo = rows["azurerm_mongo_cluster", "users", None]
    worker = rows["azurerm_container_app", "agent_orchestrator_worker", 0]
    secrets = {
        k: {e["name"]: e.get("value") for e in a.get("secret", [])}
        for k, a in {**apps, "worker": worker}.items()
    }
    public = dict(
        RELEASE,
        subscription_id=SUB,
        location=rg["location"],
        name_suffix=sql["name"].removeprefix("sql-ecommercestore-dev-"),
        photo_storage_account_name=rows["azurerm_storage_account", "photos", None][
            "name"
        ],
        knowledge_search_enabled=("azurerm_search_service", "knowledge", 0) in rows,
        payments_fulfillment_enabled=any(
            t == "azurerm_container_app_job" and n == "payments_fulfillment"
            for t, n, _ in rows
        ),
    )
    public["app_images"] = {**images, **RELEASE["app_images"]}
    registry = apps["products"].get("registry") or []
    if registry:
        public["dockerhub_username"] = registry[0]["username"]
    env = {k: settings(a) for k, a in apps.items()}
    ka = env["knowledge_api"]
    require(
        public["knowledge_search_enabled"]
        and ka.get("KA_GENERATION_MODE") == "foundry"
        and ka.get("KA_CHAT_DEPLOYMENT")
        == RELEASE["knowledge_models"]["chat_deployment"],
        "Stan nie odpowiada konfiguracji Foundry DEV.",
    )
    public["knowledge_foundry_agent"] = {
        "enabled": True,
        "project_endpoint": ka["KA_FOUNDRY_PROJECT_ENDPOINT"],
        "agent_name": ka["KA_FOUNDRY_AGENT_NAME"],
        "max_output_tokens": int(ka["KA_MAX_OUTPUT_TOKENS"]),
    }
    for role in ["ba", "qa"]:
        runtime = {
            k[len(role) + 1 :].lower(): v
            for k, v in env[role].items()
            if k.startswith((role.upper() + "_FOUNDRY_", role.upper() + "_JIRA_"))
            and "TOKEN" not in k
            and "SECRET" not in k
        }
        allowed = [
            "foundry_project_endpoint",
            "foundry_agent_name",
            "foundry_agent_version",
            "foundry_agent_mode",
            "jira_site_url",
            "jira_api_url",
            "jira_email",
            "jira_project_key",
            "jira_issue_type_id",
        ]
        public[role + "_runtime"] = {k: runtime[k] for k in allowed if k in runtime}
        name = role + "_hosted_agent"
        agent = rows.get(("azapi_data_plane_resource", name, 0))
        if agent:
            body = agent["body"]
            if isinstance(body, str):
                body = json.loads(body)
            if "type" in body and "value" in body:
                body = body["value"]
            spec = body["definition"]
            config = spec["container_configuration"]
            public[name] = {
                "project_endpoint": "https://"
                + agent["parent_id"].removeprefix("https://"),
                "project_resource_id": rows[
                    "azurerm_role_assignment", name + "_consumer", 0
                ]["scope"],
                "image_uri": config["image"],
                "model_deployment_name": spec["environment_variables"][
                    "MODEL_DEPLOYMENT_NAME"
                ],
                "rai_policy_id": spec["rai_config"]["rai_policy_name"],
                "registry_connection_id": config.get("registry_connection_id"),
            }
    public["agent_orchestrator_auth"] = {
        k: env["agent_orchestrator_api"]["AO_AUTH_" + k.upper()]
        for k in ["issuer", "audience", "jwks_url"]
    }
    public["agent_orchestrator_web_entra_client_id"] = env[
        "agent_orchestrator_web"
    ].get("AO_ENTRA_CLIENT_ID")
    public["mcp_checkout_auth"] = {
        k: env["mcp"]["ECOMMERCE_CHECKOUT_AUTH__" + k.upper()]
        for k in ["tenant_id", "api_client_id"]
    }
    for key in ["payments_stripe_enabled", "payments_stripe_checkout_vat_enabled"]:
        public[key] = env["payments"].get(key.upper(), "false").lower() == "true"
    pact = env["pact"]
    publishers = {}
    for key, value in pact.items():
        m = re.fullmatch(
            r"RegistryAuth__Publishers__([a-z0-9-]+)__ApplicationIds__\d+", key
        )
        if m:
            publishers.setdefault(m[1], []).append(value)
    require(publishers, "Nie udalo sie odtworzyc Pact.")
    ingress = apps["pact"]["ingress"][0]
    public.update(
        pact_publishers=publishers,
        pact_mongo_database_name=pact["Mongo__DatabaseName"],
        pact_mongo_timeout_seconds=int(pact["Mongo__TimeoutSeconds"]),
        pact_ingress_external=ingress["external_enabled"],
        pact_allowed_ingress_cidrs=[
            r["ip_address_range"] for r in ingress.get("ip_security_restriction", [])
        ],
    )
    w = settings(worker)
    external = False
    if w.get("AO_SUPPORTED_HANDOFF"):
        data = json.loads(w["AO_SUPPORTED_HANDOFF"])
        authoring = {
            re.sub(r"([A-Z])", r"_\1", k).lower(): data[k]
            for k in ["baSessionId", "baRunId", "draftSha256", "criterionIndex"]
        }
        external = w["AO_QA_API_URL"].startswith("https://")
        if external:
            authoring["qa_api_url"] = w["AO_QA_API_URL"]
        public["agent_orchestrator_authoring"] = authoring
    private = {}
    missing = []

    def take(name, value):
        if not value:
            value = os.environ.get("TF_VAR_" + name)
        if not value:
            missing.append(name)
        else:
            private[name] = value

    take("sql_admin_password", sql.get("administrator_login_password"))
    take("mongo_admin_password", mongo.get("administrator_password"))
    for name, (app, key) in SECRET.items():
        if name == "agent_orchestrator_qa_api_key" and not external:
            continue
        if key not in secrets[app] and (
            app == "worker"
            or name in ("dockerhub_token", "payments_stripe_webhook_secret")
        ):
            continue
        value = secrets[app].get(key)
        if (
            name in ("qa_mongodb_uri", "agent_orchestrator_mongodb_uri")
            and value
            and value == secrets["users"].get("database-connection")
        ):
            continue
        take(name, value)
    hashes = {p: secrets["pact"].get("pact-publisher-" + p) for p in publishers}
    if not all(hashes.values()):
        hashes = json.loads(os.getenv("TF_VAR_pact_publisher_token_sha256", "{}"))
    require(
        hashes.keys() == publishers.keys() and all(hashes.values()),
        "Brak kompletu hashy Pact.",
    )
    private["pact_publisher_token_sha256"] = hashes
    require(not missing, "Brak wartosci. Ustaw lokalnie TF_VAR_: " + ", ".join(missing))
    require(not public.keys() & SENSITIVE, "Blad podzialu zmiennych.")

    # Do not let an unrecognized state layout copy credential values to public inputs.
    def strings(obj):
        if isinstance(obj, dict):
            for value in obj.values():
                yield from strings(value)
        elif isinstance(obj, list):
            for value in obj:
                yield from strings(value)
        elif isinstance(obj, str):
            yield obj

    require(
        not set(strings(public)).intersection(strings(private)),
        "Poufna wartosc w danych publicznych. Przerwano.",
    )
    return public, private


def verify_revision():
    az = shutil.which("az")
    if not az:
        sys.exit("Brak az CLI. Nie potwierdzono rewizji KA.")
    print("Sprawdzam obraz i gotowosc najnowszej rewizji KA API...", flush=True)
    for _ in range(24):
        result = subprocess.run(
            [
                az,
                "containerapp",
                "show",
                "--name",
                "ca-ecommercestore-ka-api-dev",
                "--resource-group",
                RG,
                "--subscription",
                SUB,
                "--only-show-errors",
                "--output",
                "json",
                "--query",
                "properties.{latest:latestRevisionName,ready:latestReadyRevisionName,image:template.containers[0].image}",
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode:
            sys.exit("Nie udalo sie odczytac rewizji przez az. Sprawdz Container Apps.")
        status = json.loads(result.stdout)
        if (
            status["image"] == IMAGE
            and status["latest"]
            and status["latest"] == status["ready"]
        ):
            print("KA API gotowe:", status["ready"])
            return
        time.sleep(5)
    sys.exit(
        "Nie potwierdzono gotowosci obrazu w ciagu 2 minut. Sprawdz rewizje przed warm-up."
    )


def smoke():
    root = "https://ca-ecommercestore-ka-web-dev.wittyflower-559cf339.francecentral.azurecontainerapps.io/api/v1/"

    def call(endpoint, body=None):
        data = json.dumps(body).encode() if body else None
        req = urllib.request.Request(
            root + endpoint, data, {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=125) as response:
            require(response.status == 200, "Nieoczekiwany status API.")
            return json.load(response)

    cat = call("catalog")
    require(
        cat["answerMode"] == "model"
        and cat["retrievalMode"] == "azure_hybrid"
        and any(
            s["id"] == SNAPSHOT
            and s["isDemo"] is False
            and set(s["services"]) == {"invoices", "users", "payments", "products"}
            for s in cat["snapshots"]
        ),
        "Katalog nie zgadza sie z wydaniem KA-62.",
    )
    print("Katalog OK", SNAPSHOT)
    for service, question, status in [
        ("products", "Can I skip the CPU or GPU on a new phone?", "partial"),
        ("invoices", "Jak znaleźć fakturę po ID zamówienia?", "answered"),
    ]:
        print("Sprawdzam", service, flush=True)
        a = call(
            "query", {"snapshotId": SNAPSHOT, "service": service, "question": question}
        )
        require(
            a["snapshotId"] == SNAPSHOT
            and a["service"] == service
            and a["isDemo"] is False
            and a["status"] == status
            and a["answerMode"] == "evidence"
            and len(a["sections"]) == 1,
            "Nieoczekiwana odpowiedz " + service,
        )
        part = a["sections"][0]
        ids = {
            s["id"]
            for s in a["sources"]
            if s["service"] == service and s["snapshotId"] == SNAPSHOT
        }
        require(
            part["sourceIds"] and set(part["sourceIds"]) <= ids, "Nieprawidlowe zrodla."
        )
        if service == "products":
            require(
                part["type"] == "validation"
                and a["limitations"]
                and {rule["description"].split()[0] for rule in part["rules"]}
                == {"CPU", "GPU"},
                "Brak regul CPU/GPU lub ograniczen.",
            )
        else:
            require(
                part["type"] == "api_contract"
                and part["method"] == "GET"
                and part["path"] == "/invoices/by-order/{orderId}",
                "Nieprawidlowy kontrakt faktury.",
            )
        print(service, "HTTP 200", status, "OK")

    failures = []
    for case, question, approved in [
        (
            "PAY-FAQ-08-english",
            "If the provider never answers the session request, what response do I get and how can I safely repeat the call?",
            [
                "s-e4358717e835519fd27c93bee33089c9ade159033ef9575b05d4f8ad2ce485b2",
                "s-5181efe61353c992f7c43b3bda05bbaba470cd7aa1b4c47f74180a4cf306ade8",
            ],
        ),
        (
            "PAY-FAQ-17-polish",
            "Co dzieje się z zamówieniem i płatnością po wygaśnięciu sesji Stripe?",
            ["s-b7c0068b68f4428d9f79ebe505024e256a6c941f1345b482ff1c0903b9464078"],
        ),
        (
            "PAY-FAQ-19-technical",
            "Stripe success paid order invoice flow",
            [
                "s-1cbed92219d87e99486962d9ef9f2e2bb65369d5c02998e2d3ea1af2a5a45964",
                "s-aeb3700e35db0900745f438f23519acb0afd451a27b2273b1cffcdfa0072659d",
            ],
        ),
        (
            "PAY-FAQ-20-casual",
            "Paid worked but the invoice failed. How does fulfillment retry?",
            [
                "s-b514a5714cee1320239f9f8ee3e7a6463cadadf06f2737ea0ec2055f63ab44df",
                "s-5a2bfdaa0e8ff93b51985e2205f158d319f6df498ca31f868ea0cac424254456",
                "s-cf7e6c78f95978340b05ab4971ad005d808a0780cb0ec609981e7f5a1446a255",
                "s-717eac0ba41180e6fcd496fe81aeaa3ea9ff4e1b8ded6d8a7e3e6e847362d74a",
                "s-89036536a0a87b1689120d480a4c95f2b063f769db0533c8eb7c11d86b06ab6a",
            ],
        ),
    ]:
        print("Sprawdzam", case, flush=True)
        a = call(
            "query",
            {"snapshotId": SNAPSHOT, "service": "payments", "question": question},
        )
        cited = {sid for section in a["sections"] for sid in section["sourceIds"]}
        scoped = {
            src["id"]
            for src in a["sources"]
            if src["service"] == "payments" and src["snapshotId"] == SNAPSHOT
        }
        ok = (
            a["snapshotId"] == SNAPSHOT
            and a["service"] == "payments"
            and a["isDemo"] is False
            and a["status"] in ("answered", "partial")
            and cited <= scoped
            and bool(cited.intersection(approved))
        )
        print(case, a["status"], "cytowanie OK" if ok else "do sprawdzenia")
        if not ok:
            failures.append(case)
    require(not failures, "Sprawdz Payments: " + ", ".join(failures))


REPO = "MichalBoczula/ECommerceStore.KnowledgeAssistant.Api"


def read_release(args):
    if args.handoff:
        path = Path(args.handoff)
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                require(
                    archive.namelist() == ["release.json"]
                    and archive.getinfo("release.json").file_size < 1000000,
                    "Potrzebny knowledge-refresh-handoff.zip, nie reports.",
                )
                return json.loads(archive.read("release.json"))
        return json.loads(path.read_bytes())
    require(
        shutil.which("gh"),
        "Zaloguj gh CLI lub podaj --handoff .\\knowledge-refresh-handoff.zip z udanego Refresh Knowledge.",
    )
    require(args.run.isdigit(), "Podaj numer run.")
    deadline = time.monotonic() + 1800
    while True:
        info = json.loads(execute("gh", "api", f"repos/{REPO}/actions/runs/{args.run}"))
        require(
            str(info["id"]) == args.run
            and info["head_sha"] == COMMIT
            and info["head_branch"] == "main"
            and info["path"] == ".github/workflows/refresh-knowledge.yml",
            "Run nie dotyczy KA-62 na main.",
        )
        if info["status"] == "completed":
            break
        require(
            time.monotonic() < deadline, "Refresh nadal trwa. Ponow po zakonczeniu."
        )
        print("Czekam na Refresh Knowledge", args.run, info["status"], flush=True)
        time.sleep(30)
    require(
        info["conclusion"] == "success",
        "Refresh nie zakonczyl sie sukcesem. Nie odczytuje stanu Azure.",
    )
    print("Refresh Knowledge", info["id"])
    with tempfile.TemporaryDirectory() as tmp:
        execute(
            "gh",
            "run",
            "download",
            str(info["id"]),
            "--repo",
            REPO,
            "--name",
            "knowledge-refresh-handoff",
            "--dir",
            tmp,
        )
        return json.loads((Path(tmp) / "release.json").read_bytes())


def pin_release(r):
    global IMAGE
    require(
        all(r.get(k) == v for k, v in EXPECTED.items())
        and re.fullmatch(r"[a-f0-9]{64}", r.get("releaseId", "")),
        "Handoff nie odpowiada wydaniu KA-62. Sprawdz commit, releaseId, indeks i korpus.",
    )
    image = r["image"]
    require(
        isinstance(image, str)
        and re.fullmatch(
            r"docker\.io/mb0101/ecommerce-store-knowledge-assistant-api@sha256:[a-f0-9]{64}",
            image,
        ),
        "Nieprawidlowy obraz KA.",
    )
    expected = {
        **RELEASE,
        "app_images": {**RELEASE["app_images"], "knowledge_api": image},
    }
    require(
        r["terraform"] == expected
        and r["deploymentApplied"] is False
        and r["evaluation"]["retrievalCases"] == "all"
        and {"products-01", "users-01", "invoices-01", "payments-01"}
        <= set(r["evaluation"]["modelCases"]),
        "Niekompletne wydanie lub inne ustawienia Terraform.",
    )
    IMAGE = image
    RELEASE["app_images"]["knowledge_api"] = IMAGE


def main():
    parser = argparse.ArgumentParser(
        description="KA-62 DEV. Bez opcji tworzy tylko plan. Obraz przypiety do udanego Refresh Knowledge."
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--smoke",
        action="store_true",
        help="Po warm-up sprawdz rewizje, katalog i Products, Invoices i Payments (4 zapytania modelowe)",
    )
    modes.add_argument(
        "--apply", action="store_true", help="Po kontroli planu zapytaj o wdrozenie"
    )
    src = parser.add_mutually_exclusive_group()
    src.add_argument(
        "--run",
        default="51998931978",
        help="Refresh Knowledge (gh CLI), domyslnie 51998931978. Czeka do 30 min.",
    )
    src.add_argument(
        "--handoff",
        help="Zaufany knowledge-refresh-handoff.zip lub release.json z udanego run",
    )
    args = parser.parse_args()
    pin_release(read_release(args))
    print("KA-62 DEV | API", COMMIT, flush=True)
    print("Obraz:", IMAGE)
    if args.apply:
        require(shutil.which("az"), "Brak az CLI do weryfikacji rewizji po wdrozeniu.")
    if args.smoke:
        verify_revision()
        smoke()
        return
    require(shutil.which("terraform"), "Brak Terraform w PATH.")
    require(
        not any(k.upper().startswith(("TF_CLI_ARGS", "TF_LOG")) for k in os.environ),
        "Wylacz TF_LOG i TF_CLI_ARGS dla tej sesji.",
    )
    require(
        Path(".terraform/terraform.tfstate").is_file(),
        "Uruchom terraform init w katalogu DEV.",
    )
    require(Path("terraform.tf").is_file(), "Uruchom w katalogu Ecommerce.Terraform.")
    backend = json.loads(Path(".terraform/terraform.tfstate").read_bytes())["backend"]
    cfg = backend["config"]
    require(
        backend["type"] == "azurerm"
        and cfg["storage_account_name"] == "stecomtfstatemb261011"
        and cfg["container_name"] == "tfstate"
        and cfg["key"] == "ecommerce-store/simple-dev.terraform.tfstate",
        "Nieprawidlowy backend.",
    )
    require(
        execute("terraform", "workspace", "show").strip() == b"default",
        "Niewlasciwy workspace.",
    )
    print("Odczytuje stan DEV z backendu Azure...", flush=True)
    state = json.loads(execute("terraform", "state", "pull"))
    public, private = recover(state)
    del state
    folder = Path(
        tempfile.mkdtemp(prefix="KA62-", dir=os.getenv("LOCALAPPDATA") or None)
    )
    params = folder / "ka62-dev.tfvars.json"
    params.write_text(json.dumps(public, indent=2), encoding="utf-8")
    print("Konfiguracja bez sekretow:", params)
    print("Aplikacje:", len(public["app_images"]), "Poufne wejscia:", len(private))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("TF_VAR_")}
    env.update(
        {
            "TF_VAR_" + k: v if isinstance(v, str) else json.dumps(v)
            for k, v in private.items()
        }
    )
    plan = folder / "ka62.tfplan"
    print("Terraform odswieza zasoby Azure i sprawdza plan...")
    valid = False
    try:
        execute(
            "terraform",
            "plan",
            "-input=false",
            "-no-color",
            "-var-file=" + str(params),
            "-out=" + str(plan),
            env=env,
        )
        env.clear()
        digest = hashlib.sha256(plan.read_bytes()).digest()
        result = json.loads(execute("terraform", "show", "-json", str(plan)))
        require(
            not result.get("errored")
            and result.get("complete", True)
            and not result.get("deferred_changes"),
            "Niepelny plan.",
        )
        variables = result["variables"]
        require(
            variables["subscription_id"]["value"] == SUB
            and variables["app_images"]["value"] == public["app_images"],
            "Nadpisane obrazy lub subskrypcja.",
        )
        changed = False
        for key in SENSITIVE:
            require(
                variables.get(key, {}).get("value") == private.get(key),
                "Inny plik nadpisal wartosc: " + key,
            )
        for r in result["resource_changes"]:
            c = r["change"]
            if c["actions"] == ["no-op"] or r["mode"] != "managed":
                continue
            print(r["address"], c["actions"])
            require(
                c["actions"] == ["update"]
                and r["address"]
                in (
                    'azurerm_container_app.app["knowledge_api"]',
                    "azurerm_monitor_diagnostic_setting.container_apps",
                ),
                "Nieoczekiwany zakres zmian. Plan usuniety.",
            )
            if r["type"] == "azurerm_container_app":
                before, after = c["before"], c["after"]
                require(
                    container(after)["image"] == RELEASE["app_images"][r["index"]],
                    "Inny obraz KA.",
                )
                require(
                    before["id"].lower()
                    == f"/subscriptions/{SUB}/resourcegroups/{RG}/providers/microsoft.app/containerapps/ca-ecommercestore-ka-api-dev",
                    "Inne srodowisko KA.",
                )
                print("Poprzedni obraz:", container(before)["image"])
                require(
                    container(before)["image"] != container(after)["image"],
                    "Zmiana inna niz aktualizacja obrazu.",
                )
                changed = True
                container(before)["image"] = container(after)["image"]
                for key in (
                    "latest_revision_name",
                    "latest_revision_fqdn",
                    "outbound_ip_addresses",
                ):
                    if c.get("after_unknown", {}).get(key) is True:
                        before.pop(key, None)
                        after.pop(key, None)
                require(
                    before == after,
                    "Poza obrazem zmienia sie konfiguracja KA. Zweryfikuj roznice.",
                )
            else:
                before, after = c["before"], c["after"]
                before["log_analytics_destination_type"] = "Dedicated"
                require(before == after, "Nieoczekiwana zmiana diagnostyki.")
        targets = {
            r["address"]: r["change"]["after"]
            for r in result["resource_changes"]
            if r["mode"] == "managed"
        }
        require(
            container(targets['azurerm_container_app.app["knowledge_api"]'])["image"]
            == IMAGE,
            "Nieprawidlowy obraz KA API.",
        )
        if not changed:
            print("KA API juz ma oczekiwany obraz. Nie wykonuje apply.")
            verify_revision()
            return
        if args.apply:
            print("Plan prywatny:", plan)
            print(
                'W drugim oknie mozna sprawdzic lokalnie: terraform show "'
                + str(plan)
                + '"'
            )
            if (
                input("Wpisz WDRAZAM DEV, aby wykonac ten plan: ").strip()
                != "WDRAZAM DEV"
            ):
                print("Anulowano.")
                return
            require(
                hashlib.sha256(plan.read_bytes()).digest() == digest,
                "Plik planu zmienil sie.",
            )
            print("Wykonuje terraform apply...", flush=True)
            result = subprocess.run(
                ["terraform", "apply", "-input=false", "-no-color", str(plan)],
                check=False,
                capture_output=True,
            )
            if result.returncode:
                if b"saved plan is stale" in (result.stdout + result.stderr).lower():
                    sys.exit("Plan wygasl. Wygeneruj nowy ta sama komenda.")
                sys.exit(
                    "Apply nie powiodl sie. Sprawdz stan DEV i wygeneruj nowy plan. Mozliwe czesciowe zmiany."
                )
            print("Terraform apply zakonczony.", flush=True)
            plan.unlink(missing_ok=True)
            verify_revision()
        else:
            valid = True
            print("Plan prywatny (zawiera sekrety):", plan)
            print('terraform show "' + str(plan) + '"')
            print('terraform apply "' + str(plan) + '"')
            print("Po wdrozeniu usun plan z dysku.")
    finally:
        if not valid:
            plan.unlink(missing_ok=True)
            params.unlink(missing_ok=True)
            if not any(folder.iterdir()):
                folder.rmdir()


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as error:
        sys.exit(f"Smoke test: HTTP {error.code}")
    except (
        zipfile.BadZipFile,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        EOFError,
        KeyboardInterrupt,
    ) as error:
        sys.exit(
            f"Przerwano ({type(error).__name__}, linia {__import__('traceback').extract_tb(error.__traceback__)[-1].lineno}). Sprawdz handoff, Terraform oraz stan DEV."
        )
