# Offline example

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-langchain
python frameworks/kyvvu-langchain/examples/offline.py
```

`middleware.py` governs a `create_agent` agent with `KyvvuMiddleware` and blocks an
email by its recipient. It needs `pip install "kyvvu-langchain[middleware]"`.

`offline.py` uses the packaged manifest, allows one step and blocks another
before its body runs.
