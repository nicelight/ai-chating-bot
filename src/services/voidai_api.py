import aiohttp
from src.config import VOIDAI_API_KEY

API_URL = "https://api.voidai.app/v1/chat/completions"
MODEL = "gemini-2.5-flash-preview-04-17"

async def get_llm_response(history: list[dict], role: str) -> str | None:
    """
    Sends a request to the VoidAI API and returns the language model's response.

    :param history: A list of message dictionaries, e.g., [{"role": "user", "content": "Hello"}]
    :param role: The system role for the language model.
    :return: The text of the model's response, or None if an error occurs.
    """
    headers = {
        "Authorization": f"Bearer {VOIDAI_API_KEY}",
        "Content-Type": "application/json",
    }

    messages = [{"role": "system", "content": role}] + history

    payload = {
        "model": MODEL,
        "messages": messages,
    }

    async with aiohttp.ClientSession() as session:
        try:
            async with session.post(API_URL, headers=headers, json=payload) as response:
                if response.status == 200:
                    data = await response.json()
                    return data["choices"][0]["message"]["content"]
                else:
                    # In a real application, you'd want to log this error
                    print(f"Error from VoidAI API: {response.status} {await response.text()}")
                    return None
        except Exception as e:
            # And this error too
            print(f"An exception occurred while contacting VoidAI API: {e}")
            return None
