"""Read a pull request and post the review through the GitHub REST API."""
import httpx

from reviewer.core import Review, comment_body

API = "https://api.github.com"


class GitHub:
    def __init__(self, token: str, repo: str, client: httpx.Client | None = None):
        self.repo = repo
        self.http = client or httpx.Client(base_url=API, timeout=30)
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28"}

    def pull(self, number: int) -> dict:
        r = self.http.get(f"/repos/{self.repo}/pulls/{number}", headers=self.headers)
        r.raise_for_status()
        return r.json()

    def diff(self, number: int) -> str:
        r = self.http.get(f"/repos/{self.repo}/pulls/{number}",
                          headers={**self.headers, "Accept": "application/vnd.github.diff"})
        r.raise_for_status()
        return r.text

    def post_review(self, number: int, head_sha: str, review: Review) -> dict:
        """One review per run: a summary plus line comments. Never approves or requests changes, only comments.

        If GitHub rejects a line (422, e.g. the PR moved on since the diff was read), the review is posted
        again with every finding in the summary, so nothing is lost.
        """
        comments = [{"path": f.path, "line": f.line, "side": "RIGHT", "body": comment_body(f)} for f in review.comments]
        payload = {"commit_id": head_sha, "event": "COMMENT", "body": review.body(), "comments": comments}
        url = f"/repos/{self.repo}/pulls/{number}/reviews"
        r = self.http.post(url, headers=self.headers, json=payload)
        if r.status_code == 422 and comments:
            listed = "\n".join(f"- `{f.path}:{f.line}` {f.title}" for f in review.comments)
            payload = {**payload, "comments": [], "body": review.body() + "\n\n" + listed}
            r = self.http.post(url, headers=self.headers, json=payload)
        r.raise_for_status()
        return r.json()
