from abc import ABC, abstractmethod
from app.schemas.providers import ModelRequest, ModelResponse
class BaseAdapter(ABC):
    @abstractmethod
    async def generate_response(self , request:ModelRequest)->ModelResponse:
        pass
    @abstractmethod
    async def close(self,)->None:
        pass