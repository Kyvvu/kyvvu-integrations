# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ACS wire layer: a self-contained reference Guardian.

Everything in this package imports only the standard library, ``jsonschema``,
the JCS helper (``rfc8785``), ``fastapi``/``starlette`` for the server, and its
own siblings (``kyvvu_acs.acs.*`` — the boundary types in
``kyvvu_acs.acs.decider`` and the wire-only config in ``kyvvu_acs.acs.config``).
It NEVER imports ``kyvvu_engine``, ``kyvvu_templates``, ``kyvvu_acs.mapping``,
``kyvvu_acs.guardian`` or ``kyvvu_acs.settings``. See the ``README.md`` next to
this file.
"""
