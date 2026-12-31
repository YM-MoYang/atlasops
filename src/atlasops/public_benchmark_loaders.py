"""Loaders and downloaders for frozen public external RAG benchmarks."""

from __future__ import annotations

import csv
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib import request as urllib_request

BEIR_URLS = {
    "scifact": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip",
    "nfcorpus": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/nfcorpus.zip",
}
HOTPOTQA_HF_ROWS = (
    "https://datasets-server.huggingface.co/rows"
    "?dataset=hotpotqa/hotpot_qa&config=distractor&split=validation"
)
CANARD_HF_ROWS = (
    "https://datasets-server.huggingface.co/rows"
    "?dataset=gaussalgo/Canard_Wiki-augmented&config=default&split=test"
)


@dataclass(frozen=True)
class PublicDocument:
    doc_id: str
    title: str
    text: str


@dataclass(frozen=True)
class BeirDataset:
    name: str
    corpus: tuple[PublicDocument, ...]
    queries: dict[str, str]
    qrels: dict[str, dict[str, int]]


@dataclass(frozen=True)
class HotpotExample:
    example_id: str
    question: str
    answer: str
    question_type: str
    level: str
    supporting_titles: tuple[str, ...]
    passages: tuple[PublicDocument, ...]


@dataclass(frozen=True)
class CanardExample:
    dialog_id: str
    question_no: int
    history: tuple[str, ...]
    question: str
    gold_rewrite: str
    true_page_title: str
    true_context: str


def default_benchmarks_root() -> Path:
    return Path(__file__).resolve().parents[2] / "local" / "benchmarks"


def _build_opener(proxy_url: str | None = None) -> urllib_request.OpenerDirector:
    if proxy_url:
        handler = urllib_request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        return urllib_request.build_opener(handler)
    return urllib_request.build_opener()


def download_beir_dataset(
    name: str,
    *,
    root: Path | None = None,
    proxy_url: str | None = None,
) -> Path:
    if name not in BEIR_URLS:
        raise ValueError(f"unsupported BEIR dataset: {name}")
    base = (root or default_benchmarks_root()) / "beir"
    dataset_dir = base / name
    if (dataset_dir / "corpus.jsonl").is_file() and (dataset_dir / "queries.jsonl").is_file():
        return dataset_dir
    base.mkdir(parents=True, exist_ok=True)
    zip_path = base / f"{name}.zip"
    opener = _build_opener(proxy_url)
    with opener.open(BEIR_URLS[name], timeout=60) as resp:
        zip_path.write_bytes(resp.read())
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(base)
    zip_path.unlink(missing_ok=True)
    return dataset_dir


def load_beir_dataset(dataset_dir: Path, *, name: str | None = None) -> BeirDataset:
    corpus_path = dataset_dir / "corpus.jsonl"
    queries_path = dataset_dir / "queries.jsonl"
    qrels_path = dataset_dir / "qrels" / "test.tsv"
    if not qrels_path.is_file():
        qrels_path = dataset_dir / "qrels" / "dev.tsv"

    corpus: list[PublicDocument] = []
    with corpus_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            item = json.loads(line)
            corpus.append(
                PublicDocument(
                    doc_id=str(item["_id"]),
                    title=str(item.get("title", "")).strip(),
                    text=str(item.get("text", "")).strip(),
                )
            )

    queries: dict[str, str] = {}
    with queries_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            item = json.loads(line)
            queries[str(item["_id"])] = str(item["text"]).strip()

    qrels: dict[str, dict[str, int]] = {}
    with qrels_path.open("r", encoding="utf-8") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        for row in reader:
            qid = str(row["query-id"])
            cid = str(row["corpus-id"])
            score = int(float(row["score"]))
            if score <= 0:
                continue
            qrels.setdefault(qid, {})[cid] = score

    filtered_queries = {qid: queries[qid] for qid in qrels if qid in queries}
    return BeirDataset(
        name=name or dataset_dir.name,
        corpus=tuple(corpus),
        queries=filtered_queries,
        qrels=qrels,
    )


def download_hf_rows(
    base_url: str,
    dest_path: Path,
    *,
    limit: int = 300,
    proxy_url: str | None = None,
) -> Path:
    if dest_path.is_file():
        return dest_path
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    opener = _build_opener(proxy_url)
    rows: list[dict[str, object]] = []
    offset = 0
    page_size = 100
    while len(rows) < limit:
        batch = min(page_size, limit - len(rows))
        url = f"{base_url}&offset={offset}&length={batch}"
        with opener.open(url, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        fetched = payload.get("rows", [])
        if not fetched:
            break
        for entry in fetched:
            if isinstance(entry, dict) and isinstance(entry.get("row"), dict):
                rows.append(entry["row"])
        offset += len(fetched)
        if len(fetched) < batch:
            break
    with dest_path.open("w", encoding="utf-8") as handle:
        for row in rows[:limit]:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return dest_path


def download_hotpotqa_validation(
    *,
    limit: int = 300,
    root: Path | None = None,
    proxy_url: str | None = None,
) -> Path:
    dest = (root or default_benchmarks_root()) / "hotpotqa" / f"validation_{limit}.jsonl"
    return download_hf_rows(HOTPOTQA_HF_ROWS, dest, limit=limit, proxy_url=proxy_url)


def load_hotpotqa_dataset(path: Path) -> tuple[HotpotExample, ...]:
    examples: list[HotpotExample] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            supporting = tuple(dict.fromkeys(row["supporting_facts"]["title"]))
            ctx_titles = row["context"]["title"]
            ctx_sents = row["context"]["sentences"]
            passages = tuple(
                PublicDocument(
                    doc_id=f"{row['id']}::{idx}",
                    title=str(title),
                    text=" ".join(str(s).strip() for s in sentences).strip(),
                )
                for idx, (title, sentences) in enumerate(
                    zip(ctx_titles, ctx_sents, strict=True)
                )
            )
            examples.append(
                HotpotExample(
                    example_id=str(row["id"]),
                    question=str(row["question"]).strip(),
                    answer=str(row["answer"]).strip(),
                    question_type=str(row.get("type", "unknown")),
                    level=str(row.get("level", "unknown")),
                    supporting_titles=supporting,
                    passages=passages,
                )
            )
    return tuple(examples)


def download_canard_test(
    *,
    limit: int = 300,
    root: Path | None = None,
    proxy_url: str | None = None,
) -> Path:
    dest = (root or default_benchmarks_root()) / "canard" / f"test_{limit}.jsonl"
    return download_hf_rows(CANARD_HF_ROWS, dest, limit=limit, proxy_url=proxy_url)


def load_canard_dataset(path: Path) -> tuple[CanardExample, ...]:
    examples: list[CanardExample] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            history = tuple(
                str(item).strip() for item in row.get("History", []) if str(item).strip()
            )
            examples.append(
                CanardExample(
                    dialog_id=str(row["QuAC_dialog_id"]),
                    question_no=int(row["Question_no"]),
                    history=history,
                    question=str(row["Question"]).strip(),
                    gold_rewrite=str(row["Rewrite"]).strip(),
                    true_page_title=str(row.get("true_page_title", "")).strip(),
                    true_context=str(row.get("true_contexts", "")).strip(),
                )
            )
    return tuple(examples)
