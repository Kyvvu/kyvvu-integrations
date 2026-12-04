# Offline example

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-langgraph
python frameworks/kyvvu-langgraph/examples/offline.py
```

The example uses the packaged manifest, allows one step and blocks another
before its body runs.
