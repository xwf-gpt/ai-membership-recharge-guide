#!/usr/bin/env python3
"""
已退役：GitHub 主仓 -> Dev.to & Hashnode 历史同步脚本（仅供源码审查）

为避免未审稿自动发布，直接执行已禁用；原实现保留，下方历史配置不再适用。

核心能力：
1. 按文件名顺序扫描 articles/*.md（01-, 02-, 03-...），支持定时队列发布：
   默认每次运行同步 MAX_POSTS_PER_RUN=1 篇未发布文章，配合 10:00 & 19:30 定时任务实现每天自动同步 2 篇。
2. 独立渠道归因自动改写：
   仓库源文保持 ?ref=github；发布至 Dev.to 自动改写为 ?ref=devto；发布至 Hashnode 自动改写为 ?ref=hashnode。
3. 强制保留 canonical_url 回流主站 https://gptaixufei.com/...，避免跨平台重复内容降权。
4. 自动通过 Dev.to / Hashnode API 检查已发文章，防止重复发布；设置 UPDATE_EXISTING=true 可批量刷新旧文。

环境变量：
- DEVTO_API_KEY
- HASHNODE_API_KEY
- HASHNODE_PUBLICATION_ID
- MAX_POSTS_PER_RUN=1      # 每次运行最多新发篇数（0 表示不限制）
- UPDATE_EXISTING=false    # true 时会同步更新已存在文章
- DRY_RUN=false            # true 时只打印计划，不实际发请求
"""

if __name__ == "__main__":
    raise SystemExit("历史发布入口已停用；请核实平台规则及已发表记录，采用独立审核流程。")

import os
import re
import json
from pathlib import Path
from typing import Dict, Tuple, List, Optional

import requests
import yaml

ROOT_DIR = Path(__file__).resolve().parents[1]
ARTICLES_DIR = ROOT_DIR / "articles"
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"
UPDATE_EXISTING = os.getenv("UPDATE_EXISTING", "false").lower() == "true"
MAX_POSTS_PER_RUN = int(os.getenv("MAX_POSTS_PER_RUN", "1"))


def parse_frontmatter(md_text: str) -> Tuple[Dict, str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", md_text, re.DOTALL)
    if not match:
        return {}, md_text
    meta = yaml.safe_load(match.group(1)) or {}
    body = match.group(2).strip()
    return meta, body


def normalize_tags(tags) -> List[str]:
    if isinstance(tags, str):
        raw = [t.strip() for t in tags.split(",") if t.strip()]
    elif isinstance(tags, list):
        raw = [str(t).strip() for t in tags if str(t).strip()]
    else:
        raw = []
    cleaned = []
    for t in raw:
        slug = re.sub(r"[^a-z0-9]", "", t.lower())
        if slug and slug not in cleaned:
            cleaned.append(slug)
    return cleaned[:4]


def rewrite_ref_for_platform(markdown_body: str, target_ref: str) -> str:
    """将正文里指向 gptaixufei.com 的 ?ref=xxx 统一改写为目标平台归因参数。"""
    pattern = re.compile(r"(https://gptaixufei\.com[^\s\)\"'>]*?)\?ref=[a-z0-9-]+")
    return pattern.sub(rf"\1?ref={target_ref}", markdown_body)


def fetch_devto_existing(api_key: str) -> Dict[str, int]:
    headers = {"api-key": api_key}
    resp = requests.get("https://dev.to/api/articles/me/all?per_page=100", headers=headers, timeout=20)
    resp.raise_for_status()
    existing: Dict[str, int] = {}
    for item in resp.json():
        if item.get("title"):
            existing[item["title"].strip()] = item["id"]
    return existing


def sync_devto(articles: List[Tuple[Path, Dict, str]]) -> None:
    api_key = os.getenv("DEVTO_API_KEY", "").strip()
    if not api_key:
        print("[Dev.to] 跳过：未配置 DEVTO_API_KEY")
        return

    existing = {} if DRY_RUN else fetch_devto_existing(api_key)
    headers = {"api-key": api_key, "Content-Type": "application/json"}
    published_new = 0

    for path, meta, body in articles:
        if not meta.get("published", True):
            continue
        title = str(meta.get("title", path.stem)).strip()
        devto_body = rewrite_ref_for_platform(body, "devto")
        payload = {
            "article": {
                "title": title,
                "published": True,
                "body_markdown": devto_body,
                "tags": normalize_tags(meta.get("tags", ["ai", "chatgpt", "productivity", "guide"])),
                "canonical_url": meta.get("canonical_url", "https://gptaixufei.com/guides/"),
                "description": meta.get("description", "")[:250],
            }
        }
        if meta.get("cover_image"):
            payload["article"]["main_image"] = meta["cover_image"]

        existing_id: Optional[int] = existing.get(title)
        if existing_id:
            if not UPDATE_EXISTING:
                print(f"[Dev.to] 已存在，跳过: {path.name}")
                continue
            if DRY_RUN:
                print(f"[Dev.to][DRY_RUN] 将更新: {path.name} -> ID={existing_id}")
                continue
            resp = requests.put(f"https://dev.to/api/articles/{existing_id}", headers=headers, json=payload, timeout=20)
            resp.raise_for_status()
            print(f"[Dev.to] 已更新 ({path.name}): {resp.json().get('url')}")
        else:
            if MAX_POSTS_PER_RUN > 0 and published_new >= MAX_POSTS_PER_RUN:
                print(f"[Dev.to] 已达本次队列上限 ({MAX_POSTS_PER_RUN} 篇)，留待下一次定时任务: {path.name}")
                break
            if DRY_RUN:
                print(f"[Dev.to][DRY_RUN] 将新发布: {path.name} | title={title} | ref=devto")
                published_new += 1
                continue
            resp = requests.post("https://dev.to/api/articles", headers=headers, json=payload, timeout=20)
            resp.raise_for_status()
            published_new += 1
            print(f"[Dev.to] 新发布成功 ({path.name}): {resp.json().get('url')}")


def fetch_hashnode_existing(api_key: str, pub_id: str) -> Dict[str, str]:
    query = """
    query GetPublicationPosts($id: ObjectId!) {
      publication(id: $id) {
        posts(first: 50) {
          edges {
            node {
              id
              title
              slug
            }
          }
        }
      }
    }
    """
    headers = {"Authorization": api_key, "Content-Type": "application/json"}
    resp = requests.post(
        "https://gql.hashnode.com/",
        headers=headers,
        json={"query": query, "variables": {"id": pub_id}},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    edges = (((data.get("data") or {}).get("publication") or {}).get("posts") or {}).get("edges") or []
    existing: Dict[str, str] = {}
    for edge in edges:
        node = edge.get("node") or {}
        if node.get("title"):
            existing[node["title"].strip()] = node["id"]
        if node.get("slug"):
            existing[node["slug"].strip()] = node["id"]
    return existing


def sync_hashnode(articles: List[Tuple[Path, Dict, str]]) -> None:
    api_key = os.getenv("HASHNODE_API_KEY", "").strip()
    pub_id = os.getenv("HASHNODE_PUBLICATION_ID", "").strip()
    if not api_key or not pub_id:
        print("[Hashnode] 跳过：未配置 HASHNODE_API_KEY 或 HASHNODE_PUBLICATION_ID")
        return

    existing = {} if DRY_RUN else fetch_hashnode_existing(api_key, pub_id)
    headers = {"Authorization": api_key, "Content-Type": "application/json"}
    published_new = 0

    publish_mutation = """
    mutation PublishPost($input: PublishPostInput!) {
      publishPost(input: $input) {
        post {
          id
          url
          title
        }
      }
    }
    """

    for path, meta, body in articles:
        if not meta.get("published", True):
            continue
        title = str(meta.get("title", path.stem)).strip()
        slug = str(meta.get("slug", "")).strip()
        hashnode_body = rewrite_ref_for_platform(body, "hashnode")
        tags = [{"slug": t, "name": t} for t in normalize_tags(meta.get("tags", ["ai", "chatgpt", "guide"]))]

        if title in existing or (slug and slug in existing):
            print(f"[Hashnode] 已存在，跳过: {path.name}")
            continue

        if MAX_POSTS_PER_RUN > 0 and published_new >= MAX_POSTS_PER_RUN:
            print(f"[Hashnode] 已达本次队列上限 ({MAX_POSTS_PER_RUN} 篇)，留待下一次定时任务: {path.name}")
            break

        variables = {
            "input": {
                "publicationId": pub_id,
                "title": title,
                "subtitle": str(meta.get("subtitle", meta.get("description", "")))[:200],
                "contentMarkdown": hashnode_body,
                "tags": tags,
                "originalArticleURL": meta.get("canonical_url", "https://gptaixufei.com/guides/"),
            }
        }
        if slug:
            variables["input"]["slug"] = slug

        if DRY_RUN:
            print(f"[Hashnode][DRY_RUN] 将新发布: {path.name} | title={title} | ref=hashnode")
            published_new += 1
            continue

        resp = requests.post(
            "https://gql.hashnode.com/",
            headers=headers,
            json={"query": publish_mutation, "variables": variables},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        if "errors" in data:
            print(f"[Hashnode] 发布返回错误 ({path.name}):", json.dumps(data["errors"], ensure_ascii=False))
        else:
            post = data["data"]["publishPost"]["post"]
            published_new += 1
            print(f"[Hashnode] 新发布成功 ({path.name}): {post.get('url')}")


def main() -> None:
    if not ARTICLES_DIR.exists():
        print(f"未找到文章目录: {ARTICLES_DIR}")
        return

    md_files = sorted(ARTICLES_DIR.glob("*.md"))
    parsed = []
    for f in md_files:
        meta, body = parse_frontmatter(f.read_text(encoding="utf-8"))
        parsed.append((f, meta, body))

    print(f"共加载 {len(parsed)} 篇队列文章，MAX_POSTS_PER_RUN={MAX_POSTS_PER_RUN}, DRY_RUN={DRY_RUN}")
    sync_devto(parsed)
    sync_hashnode(parsed)
