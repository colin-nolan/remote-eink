from typing import override

from remote_eink.transformers.simple import SimpleImageTransformer
from test.transformers.test_base import AbstractTest


class TestSimpleImageTransformer(
    AbstractTest.TestImageTransformer[SimpleImageTransformer],
):
    @override
    def create_image_transformer(self, *args, **kwargs) -> SimpleImageTransformer:
        return SimpleImageTransformer()
