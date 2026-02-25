from dataclasses import dataclass, field
from typing import List, Dict, Optional


@dataclass
class VehicleOptions:
    code: str
    description: str


@dataclass
class VehicleImages:
    exterior: List[str] = field(default_factory=list)
    interior: List[str] = field(default_factory=list)


@dataclass
class VehicleData:
    vin: str
    main_info: Dict[str, str] = field(default_factory=dict)
    options: List[VehicleOptions] = field(default_factory=list)
    images: VehicleImages = field(default_factory=VehicleImages)

    def to_dict(self):
        return {
            "vin": self.vin,
            "main_info": self.main_info,
            "options": [{"code": opt.code, "description": opt.description} for opt in self.options],
            "images": {
                "exterior": self.images.exterior,
                "interior": self.images.interior,
            }
        }