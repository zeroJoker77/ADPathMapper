## AD Attack Path Mapper

Tooling and methodology for identifying attack paths in Active Directory environments — surfacing privilege-escalation chains and misconfigurations that lead from a low-privileged foothold to Domain Admin, in authorized lab and assessment environments.
Originally built in 2020 during penetration testing engagements; refactored and open-sourced in 2026.

## Overview

Active Directory misconfigurations (excessive delegation, nested group membership, ACL abuse, etc.) rarely show up as a single finding — their risk comes from the *path* they form together. This project collects and analyzes AD objects to surface those paths, inspired by graph-based approaches like BloodHound, and documents the methodology used to interpret and prioritize them during an assessment.

## Scope

- Enumeration of users, groups, computers, ACLs, and trust relationships
- Graph construction of potential privilege-escalation paths
- Identification of common misconfiguration patterns (e.g., Kerberoastable accounts, unconstrained delegation, dangerous ACLs)
- Methodology notes on how each finding is validated and reported

## Requirements

- Python 3.10+
- A collected AD dataset (e.g., via standard collection tooling) or lab access with appropriate permissions

## Usage

```bash
python ad_map.py --input collected_data/ --output paths.json
```

Findings are output as a structured path list, intended to be cross-referenced with a BloodHound-style graph during review.

## Methodology

Each identified path is validated manually before being reported, and classified by:
- Starting privilege level required
- Technique used at each hop (mapped to MITRE ATT&CK where applicable)
- Business impact of the resulting privilege level

## Limitations

- Analysis quality depends entirely on the completeness of the collected dataset
- Does not execute any exploitation — mapping and analysis only

## Security Considerations — Authorized Use Only

This project is intended for use only in Active Directory environments you own or are explicitly authorized to assess. Collecting AD data or mapping privilege paths in an environment without authorization is inappropriate and may be unlawful.

## License

MIT
