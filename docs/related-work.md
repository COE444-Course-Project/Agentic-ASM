# Closest related work

Searched on 22 December 2026 with six web searches about BOLA testing, access control repair and API versions. The papers were
read through a summarising tool: the main parts closely, some final sections only as a summary, and the evaluation of the fourth
paper not at all. Read them in full before you cite them. This is not a full literature review.

| Paper | What it does | Repairs, and checks the repair? | Follows several versions of an API? |
|---|---|---|---|
| [AuthProbe](https://arxiv.org/abs/2607.20574) | Tests an API before release as two or more users, from its OpenAPI file. Closest to our attack part. Tested on two services its author wrote | No repair | Not found |
| [BACGuard](https://arxiv.org/abs/2611.10157) | A proxy in front of an unchanged application that rebuilds ownership from the database and sessions. Closest to our guard. Tested on VAmPI and other applications | Makes rules, but does not replay attacks to check them | Not found |
| [BAC-Bench](https://arxiv.org/abs/2610.34290) | Lets language models repair 46 real access flaws in source code. Closest to our repair check | Yes, with a replayed attack and a test of normal use | Not found. Each flaw belongs to one fixed version |
| [Cross-Evidence Authorization State Learning](https://arxiv.org/abs/2611.00738) | Learns from traffic who may reach what, and blocks at a gateway. Handles access that is withdrawn or handed over | No repair | Not found. "Change" there means changed permissions |

Earlier known work: [AutoRestTest](https://arxiv.org/abs/2411.07098) finds links between endpoints with embeddings and
reinforcement learning, and [BOLABuster](https://unit42.paloaltonetworks.com/automated-bola-detection-and-ai/) does it with a
language model. Both are for testing.

## What this means for us

- **Not new by themselves:** attacking as two users from an OpenAPI file, a proxy with ownership rules, and checking a repair by
  replaying the attack and normal use.
- **Not found in any of them:** following repairs through later versions, and measuring how often a new version opens another way to
  data that was already protected.
- Still to read: Hwang, Williams and Vouk, "Access control policy evolution: an empirical study" (HotSoS 2014), and
  BACScan (CCS 2025).

## Possible targets

[BAC-Bench](https://github.com/TianMaXingK/BAC-BENCH) has flaws in BookWyrm, Memos, Apache InLong, OpenEMR, XWiki and Nextcloud,
each with the official patch, an attack script, a test of normal use and a Docker environment. We looked at its description, and
have not run it. Its repository states no licence, so ask the authors before you copy anything from it into ours.
