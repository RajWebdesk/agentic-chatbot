"""Test-wide safety settings.

Your real `.env` may select a real AI (for example AI_PROVIDER=gemini) and hold a real key.
Tests must NEVER use them: that would send test traffic to a paid or privacy-sensitive
service and make results depend on your machine. Environment variables beat `.env` files,
so these lines force the safe fake AI for the whole test run. This file must not import
anything from `app`, because it has to run before the settings are read.
"""

import os

os.environ["AI_PROVIDER"] = "fake"
os.environ["OPENAI_API_KEY"] = ""
os.environ["OPENAI_MODEL"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["GEMINI_MODEL"] = ""
os.environ["GEMINI_KEY_IS_PAID"] = "false"
os.environ["AI_REASONING_EFFORT"] = ""
os.environ["TOKEN_ENCRYPTION_KEY"] = ""  # tests make their own throwaway keys
os.environ["COMMERCE_USE_REAL_STORE"] = "false"  # tests never use a real store connection
os.environ["KNOWLEDGE_USE_UPLOADED_DOCUMENTS"] = "false"  # tests never depend on documents in your development database
os.environ["ENVIRONMENT"] = "development"
