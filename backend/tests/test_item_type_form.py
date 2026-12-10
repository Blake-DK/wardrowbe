from app.models.item import ClothingItem


def test_type_is_stored_lower_case_with_hyphens():
    assert ClothingItem(type="Tank top").type == "tank-top"
    assert ClothingItem(type=" hair_accessory ").type == "hair-accessory"
    assert ClothingItem(type="t-shirt").type == "t-shirt"
