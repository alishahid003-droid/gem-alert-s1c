from dotenv import load_dotenv
load_dotenv()
import inspect
import executor.books as books

print("=== can_open source ===")
print(inspect.getsource(books.can_open))
