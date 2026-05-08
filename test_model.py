import os
import google.generativeai as genai
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv('GEMINI_API_KEY')
genai.configure(api_key=api_key)

print(f"Testing model: gemini-flash-latest")
try:
    model = genai.GenerativeModel('gemini-flash-latest')
    response = model.generate_content("Hello, this is a test. Please respond with 'Ready'.")
    print(f"Response: {response.text}")
except Exception as e:
    print(f"Error: {e}")
