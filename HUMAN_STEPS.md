# Human steps (exact click paths)

Everything in this repository that can be done without an account has been done and verified by
command. The steps below need a human with a browser. They are in dependency order.

## 1. Kaggle account and joining the competition

1. Open <https://www.kaggle.com/competitions/physical-engineerings-last-exam/overview>.
2. Sign in (or create a Kaggle account). Kaggle requires **phone verification** before an account
   may enter a competition: top-right avatar → *Settings* → *Phone verification* → enter the code.
3. Back on the competition page, press **Join Competition** and accept the competition rules when
   the dialog appears. The rules tab is `/rules` on the same URL.
4. One submission per team. If a team is formed, do it **before** submitting: *Team* tab →
   *Invite team-mates*; a team can no longer be changed after the deadline.

## 2. Accept the gated dev-set dataset (needed for `artifacts/`)

This is the one step that blocks a real dev run (see `BLOCKERS.md` B1).

1. Open <https://huggingface.co/datasets/google/physical-engineerings-last-exam>.
2. Sign in / create a Hugging Face account, then press **Agree and access repository**
   (the gate is `auto`, so approval is immediate).
3. Create a read token: <https://huggingface.co/settings/tokens> → *New token* → type *Read*.
4. In this repository:
   ```bash
   export HF_TOKEN=<the token>            # do not commit it
   uv run python eval/run.py .            # downloads the 29 dev tasks, runs the harness, writes artifacts/
   git add -A artifacts && git commit -m "M4: dev-set artifacts"
   ```
   The harness itself needs no changes; `submission.yaml` already declares
   `google-cloud/gemini-3.8-flash`, and the evaluator injects that model's key at Stage 2.
5. Also re-run the two figures that depend on the dev set, then verify both kit commands:
   ```bash
   uv run python -m kit artifacts .       # must print nothing missing
   MODEL_PROXY_URL=<docker-reachable proxy URL> MODEL_PROXY_KEY=<key> \
     uv run python -m kit check .         # must exit 0, all lines PASS
   ```
   The `MODEL_PROXY_URL` endpoint has to be reachable from inside Docker. A bridge bound to
   `127.0.0.1` is not (that is why it fails here, `BLOCKERS.md` B5); publish one on an address the
   Docker bridge can reach, e.g.
   `socat TCP-LISTEN:8083,fork,reuseaddr,bind=172.17.0.1 TCP:127.0.0.1:8083`.

## 3. Submit the writeup on Kaggle

1. Confirm the commit that contains `submission.yaml`, `serve.py`, `harness.py`, `LICENSE` and
   `artifacts/` is pushed to <https://github.com/afei8732-hub/ple-harness> (public).
2. Copy the 40-character commit SHA:
   `git -C /root/hackathons/ple-harness rev-parse HEAD`.
3. On the competition page open **Writeups** → **New Writeup**.
4. Title, then paste `WRITEUP.md` into the body. Put the 40-character SHA in the **first line** of
   the body, above the title text. (`WRITEUP.md` deliberately does not contain the SHA: editing it
   would change the SHA.)
5. **Media Gallery**: upload `figures/cover.png` as the cover, then `figures/architecture.png`,
   `figures/score_vs_cost.png`, `figures/failure_breakdown.png`. Each needs a caption; captions
   are provided at the end of `WRITEUP.md`.
6. **Project Links** → add the repository URL `https://github.com/afei8732-hub/ple-harness`.
7. Press **Submit** before **2027-01-06 07:59 Beijing time** (2027-01-05 23:59 UTC). Late
   submissions are not accepted; the writeup can be edited until the deadline.
8. Optional: install the `ple-submission` GitHub App only if the repository is ever made private.

## 4. Only if the entry places

1. Complete the tax form Kaggle asks for (it appears under *Settings* → *Tax*).
2. Accept the prize paperwork Kaggle sends by e-mail.

## Not needed

- No Google Cloud project, no billing account, no credit card: the sponsored
  `google-cloud/<id>` models are injected by the evaluator, and this repository's local
  development used a self-hosted model (see `docs/LOCAL_DEV.md`).
- No purchase of any kind.
