---
name: unity-csharp-gameplay
description: "Build modular Unity C# runtime gameplay mechanics, MonoBehaviour lifecycle code, physics, and ScriptableObject hooks safely."
category: coding
---

# Unity C# Gameplay Engineering
- Önce Unity sürüm profilini netleştir: Unity 2022.3 LTS (`Rigidbody.velocity`) ile Unity 6 (`Rigidbody.linearVelocity`) API farklarını ayır.
- Yaşam döngüsü disiplini uygula: bileşen önbellekleme `Awake()`, event abonelikleri `OnEnable()` / `OnDisable()`, sürekli fizik `FixedUpdate()`.
- Sıcak döngülerde önbelleksiz `GetComponent<T>()`, LINQ ve her kare dizi tahsisi üreten çağrılardan kaçın; `CompareTag` ve `Animator.StringToHash` kullan.
- `Reload Domain: Disabled` için `static` durumları `SubsystemRegistration` ile sıfırla; runtime koda korumasız `UnityEditor` sızdırma.
- Hesaplama mantığını EditMode NUnit testleriyle test edilebilir saf C# metotlarına ayır ve manuel Inspector adımlarını ekle.
