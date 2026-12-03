from dotenv import load_dotenv
load_dotenv()
import json
import inspect
import executor.books as books

src = inspect.getsource(books.status)
print("=== books.status() source ===")
print(src)
