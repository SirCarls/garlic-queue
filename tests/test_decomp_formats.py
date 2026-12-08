"""Tests for decomp_formats.py (value_decode and xbox_exe). No game files: the XBE and XEX headers are built
here with struct.pack. Runs in a few seconds; c++filt and numpy are used only when present.

Run from the project folder:  python -m unittest discover -s tests -p test_decomp_formats.py -v
"""
import json
import os
import random
import shutil
import struct
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from garlic_queue import decomp_formats as df  # noqa: E402
from garlic_queue.decomp_formats import call, float_decode, float_encode, msvc_demangle  # noqa: E402

try:                                   # optional cross-check only; nothing is installed for it
    import numpy
except ImportError:
    numpy = None

# Mangled name -> expected text. The names come from two small C++ files written for these tests, compiled with
# clang++ --target=i686-pc-windows-msvc and --target=x86_64-pc-windows-msvc (-std=c++17); the expected text is
# llvm-undname 18's output for each name, plus a few hand-written names for features the compiler didn't emit.
MSVC_PAIRS = """
??$?0H@Op@@QAE@H@Z	public: __thiscall Op::Op<int>(int)
??$?0M@Op@@QAE@M@Z	public: __thiscall Op::Op<float>(float)
??$as@H@Op@@QBEHXZ	public: int __thiscall Op::as<int>(void) const
??$as@U?$Pair@HM@@@Op@@QBE?AU?$Pair@HM@@XZ	public: struct Pair<int, float> __thiscall Op::as<struct Pair<int, float>>(void) const
??$tbool@$00@@YAXXZ	void __cdecl tbool<1>(void)
??$tfn@P6AHH@Z@@YAXP6AHH@Z@Z	void __cdecl tfn<int (__cdecl *)(int)>(int (__cdecl *)(int))
??$tfn@U?$Pair@U?$Box@H@@U1@@@@@YAXU?$Pair@U?$Box@H@@U1@@@@Z	void __cdecl tfn<struct Pair<struct Box<int>, struct Box<int>>>(struct Pair<struct Box<int>, struct Box<int>>)
??$tfn@W4Big@@@@YAXW4Big@@@Z	void __cdecl tfn<enum Big>(enum Big)
??$tfn@W4Wide@@@@YAXW4Wide@@@Z	void __cdecl tfn<enum Wide>(enum Wide)
??$tmax@H@@YAHHH@Z	int __cdecl tmax<int>(int, int)
??$tmax@M@@YAMMM@Z	float __cdecl tmax<float>(float, float)
??$tnum@$0?0@@YAHXZ	int __cdecl tnum<-1>(void)
??$tnum@$04@@YAHXZ	int __cdecl tnum<5>(void)
??$tnum@$0DOI@@@YAHXZ	int __cdecl tnum<1000>(void)
??$tref@UOp@@@@YAXABUOp@@@Z	void __cdecl tref<struct Op>(struct Op const &)
??$tsort@D@@YAXPADH@Z	void __cdecl tsort<char>(char *, int)
??$tsort@PAVEntity@@@@YAXPAPAVEntity@@H@Z	void __cdecl tsort<class Entity *>(class Entity **, int)
??$vpack@$$V@@YAXXZ	void __cdecl vpack<>(void)
??$vpack@HND@@YAXHND@Z	void __cdecl vpack<int, double, char>(int, double, char)
??0?$Array@H@@QAE@XZ	public: __thiscall Array<int>::Array<int>(void)
??0?$Array@PBD@@QAE@XZ	public: __thiscall Array<char const *>::Array<char const *>(void)
??0?$Array@U?$Array@H@@@@QAE@XZ	public: __thiscall Array<struct Array<int>>::Array<struct Array<int>>(void)
??0?$Array@UVec3@@@@QAE@XZ	public: __thiscall Array<struct Vec3>::Array<struct Vec3>(void)
??0A@@QAE@XZ	public: __thiscall A::A(void)
??0Base1@@QAE@XZ	public: __thiscall Base1::Base1(void)
??0Base2@@QAE@XZ	public: __thiscall Base2::Base2(void)
??0B@@QAE@XZ	public: __thiscall B::B(void)
??0C@@QAE@XZ	public: __thiscall C::C(void)
??0Entity@@QAE@ABV0@@Z	public: __thiscall Entity::Entity(class Entity const &)
??0Entity@@QAE@HPBD@Z	public: __thiscall Entity::Entity(int, char const *)
??0Entity@@QAE@XZ	public: __thiscall Entity::Entity(void)
??0Multi@@QAE@XZ	public: __thiscall Multi::Multi(void)
??_0Op@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator/=(int)
??0Op@@QAE@XZ	public: __thiscall Op::Op(void)
??0Player@@QAE@XZ	public: __thiscall Player::Player(void)
??0VB@@QAE@XZ	public: __thiscall VB::VB(void)
??1?$Array@H@@QAE@XZ	public: __thiscall Array<int>::~Array<int>(void)
??1?$Array@PBD@@QAE@XZ	public: __thiscall Array<char const *>::~Array<char const *>(void)
??1?$Array@U?$Array@H@@@@QAE@XZ	public: __thiscall Array<struct Array<int>>::~Array<struct Array<int>>(void)
??1?$Array@UVec3@@@@QAE@XZ	public: __thiscall Array<struct Vec3>::~Array<struct Vec3>(void)
??1A@@UAE@XZ	public: virtual __thiscall A::~A(void)
??1C@@UAE@XZ	public: virtual __thiscall C::~C(void)
??1Entity@@UAE@XZ	public: virtual __thiscall Entity::~Entity(void)
??_1Op@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator%=(int)
??1Player@@UAE@XZ	public: virtual __thiscall Player::~Player(void)
??1VB@@UAE@XZ	public: virtual __thiscall VB::~VB(void)
??2Entity@@SAPAXI@Z	public: static void * __cdecl Entity::operator new(unsigned int)
??_2Op@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator>>=(int)
??3Entity@@SAXPAX@Z	public: static void __cdecl Entity::operator delete(void *)
??_3Op@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator<<=(int)
??3@YAXPAX@Z	void __cdecl operator delete(void *)
??4Entity@@QAEAAV0@ABV0@@Z	public: class Entity & __thiscall Entity::operator=(class Entity const &)
??_4Op@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator&=(int)
??5Entity@@QAEAAV0@H@Z	public: class Entity & __thiscall Entity::operator>>(int)
??_5Op@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator|=(int)
??6Entity@@QAEAAV0@H@Z	public: class Entity & __thiscall Entity::operator<<(int)
??_6Op@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator^=(int)
??_7A@@6B@	const A::`vftable'
??_7B@@6B@	const B::`vftable'
??_7Base1@@6B@	const Base1::`vftable'
??_7Base2@@6B@	const Base2::`vftable'
??_7C@@6BA@@@	const C::`vftable'{for `A'}
??_7C@@6BB@@@	const C::`vftable'{for `B'}
??7Entity@@QBE_NXZ	public: bool __thiscall Entity::operator!(void) const
??_7Multi@@6BBase1@@@	const Multi::`vftable'{for `Base1'}
??_7Multi@@6BBase2@@@	const Multi::`vftable'{for `Base2'}
??_7type_info@@6B@	const type_info::`vftable'
??_7VB@@6B@	const VB::`vftable'
??8Entity@@QBE_NABV0@@Z	public: bool __thiscall Entity::operator==(class Entity const &) const
??_8VB@@7B@	const VB::`vbtable'
??9Entity@@QBE_NABV0@@Z	public: bool __thiscall Entity::operator!=(class Entity const &) const
?a@Base1@@UAEXXZ	public: virtual void __thiscall Base1::a(void)
?add@Inventory@Player@@QAEXH@Z	public: void __thiscall Player::Inventory::add(int)
??AEntity@@QBEHH@Z	public: int __thiscall Entity::operator[](int) const
?a@Multi@@UAEXXZ	public: virtual void __thiscall Multi::a(void)
?anon_func@?A0xCA0480CB@@YAHH@Z	int __cdecl `anonymous namespace'::anon_func(int)
?at@?$Array@H@@QAEAAHH@Z	public: int & __thiscall Array<int>::at(int)
?at@?$Array@U?$Array@H@@@@QAEAAU?$Array@H@@H@Z	public: struct Array<int> & __thiscall Array<struct Array<int>>::at(int)
?b@Base2@@UAEXXZ	public: virtual void __thiscall Base2::b(void)
??BEntity@@QAEPAHXZ	public: int * __thiscall Entity::operator int *(void)
?b@Multi@@UAEXXZ	public: virtual void __thiscall Multi::b(void)
??BOp@@QBE?AUA@@XZ	public: struct A __thiscall Op::operator struct A(void) const
??BOp@@QBEPBDXZ	public: char const * __thiscall Op::operator char const *(void) const
??_C@_01FJMABOPO@x?$AA@	"x"
??_C@_01KGKMHCOC@e?$AA@	"e"
??_C@_01MCMALHOG@a?$AA@	"a"
??_C@_19FINJPIIF@?$AAw?$AAi?$AAd?$AAe?$AA?$AA@	L"wide"
??CEntity@@QAEPAV0@XZ	public: class Entity * __thiscall Entity::operator->(void)
?counter@?1??use_static_local@@YAHXZ@4HA	int `int __cdecl use_static_local(void)'::`2'::counter
?create@Entity@@SAPAV1@H@Z	public: static class Entity * __cdecl Entity::create(int)
?d@Deeper@Deep@inner@outer@@QAEXPAU234@PAU1234@AAU234@@Z	public: void __thiscall outer::inner::Deep::Deeper::d(struct outer::inner::Deep *, struct outer::inner::Deep::Deeper *, struct outer::inner::Deep &)
??DEntity@@QBEHXZ	public: int __thiscall Entity::operator*(void) const
?draw@render@game@@YAXPAUMesh@12@H@Z	void __cdecl game::render::draw(struct game::render::Mesh *, int)
??_DVB@@QAEXXZ	public: void __thiscall VB::`vbase dtor'(void)
??EEntity@@QAEAAV0@XZ	public: class Entity & __thiscall Entity::operator++(void)
??EEntity@@QAE?AV0@H@Z	public: class Entity __thiscall Entity::operator++(int)
??_EVB@@$4PPPPPPPM@A@AEPAXI@Z	[thunk]: public: virtual void * __thiscall VB::`vector deleting dtor'`vtordisp{-4, 0}'(unsigned int)
?f_arr@@YAXPAY03HAAY112H@Z	void __cdecl f_arr(int (*)[4], int (&)[2][3])
?f@A@@UAEXXZ	public: virtual void __thiscall A::f(void)
?f_backref@@YAXPAUVec3@@0ABU1@1@Z	void __cdecl f_backref(struct Vec3 *, struct Vec3 *, struct Vec3 const &, struct Vec3 const &)
?f_bool@@YA_N_N@Z	bool __cdecl f_bool(bool)
?f@B@@UAEXXZ	public: virtual void __thiscall B::f(void)
?f_chars@@YADDC_W@Z	char __cdecl f_chars(char, signed char, wchar_t)
?f_class@@YAXPAVEntity@@ABV1@UVec3@@PATBits@@W4Color@@W4Small@@@Z	void __cdecl f_class(class Entity *, class Entity const &, struct Vec3, union Bits *, enum Color, enum Small)
?f@C@@UAEXXZ	public: virtual void __thiscall C::f(void)
?f@C@@W3AEXXZ	[thunk]: public: virtual void __thiscall C::f`adjustor{4}'(void)
?f@C@@W7EAAXXZ	[thunk]: public: virtual void __cdecl C::f`adjustor{8}'(void)
?f_fast@@YAXHH@Z	void __cdecl f_fast(int, int)
?f_fast@@YIXHH@Z	void __fastcall f_fast(int, int)
?f_float@@YAMMNO@Z	float __cdecl f_float(float, double, long double)
?f_fnptr@@YAXP6AHHM@ZP6AXXZ@Z	void __cdecl f_fnptr(int (__cdecl *)(int, float), void (__cdecl *)(void))
?f_i64@@YA_J_J_K@Z	__int64 __cdecl f_i64(__int64, unsigned __int64)
?find@?$Map@HPAVEntity@@@@QAEPAPAVEntity@@ABH@Z	public: class Entity ** __thiscall Map<int, class Entity *>::find(int const &)
?find@?$Map@UPlayer@game@@U?$Array@H@@@@QAEPAU?$Array@H@@ABUPlayer@game@@@Z	public: struct Array<int> * __thiscall Map<struct game::Player, struct Array<int>>::find(struct game::Player const &)
?f_int@@YAHH@Z	int __cdecl f_int(int)
?f_long@@YAJJK@Z	long __cdecl f_long(long, unsigned long)
?f_noexcept@@YAXXZ	void __cdecl f_noexcept(void)
?f_ns@@YAXPAUMesh@render@game@@AAUPlayer@3@PBVTexture@23@@Z	void __cdecl f_ns(struct game::render::Mesh *, struct game::Player &, class game::render::Texture const *)
?f_null@@YA$$T$$T@Z	std::nullptr_t __cdecl f_null(std::nullptr_t)
??FOp@@QAEAAU0@XZ	public: struct Op & __thiscall Op::operator--(void)
?f_ptrs@@YAXPAHPBHQAHPBQBD@Z	void __cdecl f_ptrs(int *, int const *, int *const, char const *const *)
?f_refs@@YAXAAHABH$$QAH@Z	void __cdecl f_refs(int &, int const &, int &&)
?f_std@@YAXH@Z	void __cdecl f_std(int)
?f_std@@YGXH@Z	void __stdcall f_std(int)
?f_uchar@@YA_S_S_U@Z	char16_t __cdecl f_uchar(char16_t, char32_t)
?f_uint@@YAIIGE@Z	unsigned int __cdecl f_uint(unsigned int, unsigned short, unsigned char)
?f_variadic@@YAHPBDZZ	int __cdecl f_variadic(char const *, ...)
?f@VB@@$4PPPPPPPM@A@AEXXZ	[thunk]: public: virtual void __thiscall VB::f`vtordisp{-4, 0}'(void)
?f@VB@@$4PPPPPPPM@A@EAAXXZ	[thunk]: public: virtual void __cdecl VB::f`vtordisp{-4, 0}'(void)
?f@VB@@UAEXXZ	public: virtual void __thiscall VB::f(void)
?f_vec@@YQHH@Z	int __vectorcall f_vec(int)
?f_voidptr@@YAPAXPAPAXI@Z	void * __cdecl f_voidptr(void **, unsigned int)
?f_void@@YAXXZ	void __cdecl f_void(void)
?f_volatile@@YAXPCHPDH@Z	void __cdecl f_volatile(int volatile *, int const volatile *)
??_GA@@UAEPAXI@Z	public: virtual void * __thiscall A::`scalar deleting dtor'(unsigned int)
?g@B@@UAEXXZ	public: virtual void __thiscall B::g(void)
??_GC@@UAEPAXI@Z	public: virtual void * __thiscall C::`scalar deleting dtor'(unsigned int)
??GEntity@@QBE?AV0@XZ	public: class Entity __thiscall Entity::operator-(void) const
?get@?$Fixed@H$0?2@@QBEHH@Z	public: int __thiscall Fixed<int, -3>::get(int) const
?get@?$Fixed@M$0BA@@@QBEMH@Z	public: float __thiscall Fixed<float, 16>::get(int) const
?get@?$Handle@VEntity@@@game@@QBEPAVEntity@@XZ	public: class Entity * __thiscall game::Handle<class Entity>::get(void) const
?get_field@Entity@@QAEPQ1@HXZ	public: int Entity::* __thiscall Entity::get_field(void)
?get_handler@Entity@@QAEP81@AEXH@ZXZ	public: void (__thiscall Entity::* __thiscall Entity::get_handler(void))(int)
?get@Inner@?$Box@M@@QAEMXZ	public: float __thiscall Box<float>::Inner::get(void)
?get@Inventory@Player@@SAPAU12@XZ	public: static struct Player::Inventory * __cdecl Player::Inventory::get(void)
?global_cptr@@3PBHB	int const *global_cptr
?global_ents@@3PAPAVEntity@@A	class Entity **global_ents
?global_fnptr@@3P6AHH@ZA	int (__cdecl *global_fnptr)(int)
?global_fnptr@@3P6AHH@ZEA	int (__cdecl *global_fnptr)(int)
?global_int@@3HA	int global_int
?global_vec@@3UVec3@@A	struct Vec3 global_vec
?global_vol@@3HC	int volatile global_vol
?g_score@game@@3HA	int game::g_score
?g_speeds@game@@3PAMA	float *game::g_speeds
??_GVB@@UAEPAXI@Z	public: virtual void * __thiscall VB::`scalar deleting dtor'(unsigned int)
?health@Entity@@QBEHXZ	public: int __thiscall Entity::health(void) const
??HEntity@@QBE?AV0@ABV0@@Z	public: class Entity __thiscall Entity::operator+(class Entity const &) const
??IOp@@QBE?AU0@H@Z	public: struct Op __thiscall Op::operator&(int) const
??JOp@@QAEHH@Z	public: int __thiscall Op::operator->*(int)
??KOp@@QBE?AU0@H@Z	public: struct Op __thiscall Op::operator/(int) const
??LOp@@QBE?AU0@H@Z	public: struct Op __thiscall Op::operator%(int) const
?m@?$MemArg@$0A@@@SAXXZ	public: static void __cdecl MemArg<0>::m(void)
?make@?$Array@H@@SAPAU1@XZ	public: static struct Array<int> * __cdecl Array<int>::make(void)
??MEntity@@QBE_NABV0@@Z	public: bool __thiscall Entity::operator<(class Entity const &) const
?method_lv@Entity@@QEGAAXXZ	public: void __cdecl Entity::method_lv(void) &
?method_lv@Entity@@QGAEXXZ	public: void __thiscall Entity::method_lv(void) &
?method_rv@Entity@@QEHAAXXZ	public: void __cdecl Entity::method_rv(void) &&
?method_rv@Entity@@QHAEXXZ	public: void __thiscall Entity::method_rv(void) &&
?move@Entity@@QAEXABUVec3@@@Z	public: void __thiscall Entity::move(struct Vec3 const &)
??NOp@@QBE_NABU0@@Z	public: bool __thiscall Op::operator<=(struct Op const &) const
?ns_func@game@@YAHH@Z	int __cdecl game::ns_func(int)
??OOp@@QBE_NABU0@@Z	public: bool __thiscall Op::operator>(struct Op const &) const
?p@?$PtrArg@$1?global_target@@3HA@@SAXXZ	public: static void __cdecl PtrArg<&int global_target>::p(void)
??POp@@QBE_NABU0@@Z	public: bool __thiscall Op::operator>=(struct Op const &) const
?priv@Entity@@AAEXH@Z	private: void __thiscall Entity::priv(int)
?prot@Entity@@IAEXH@Z	protected: void __thiscall Entity::prot(int)
?push@?$Array@H@@QAEXABH@Z	public: void __thiscall Array<int>::push(int const &)
?push@?$Array@PBD@@QAEXABQBD@Z	public: void __thiscall Array<char const *>::push(char const *const &)
?push@?$Array@UVec3@@@@QAEXABUVec3@@@Z	public: void __thiscall Array<struct Vec3>::push(struct Vec3 const &)
??QOp@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator,(int)
??_R0?AUA@@@8	struct A `RTTI Type Descriptor'
??_R0?AUB@@@8	struct B `RTTI Type Descriptor'
??_R0?AUBase1@@@8	struct Base1 `RTTI Type Descriptor'
??_R0?AUBase2@@@8	struct Base2 `RTTI Type Descriptor'
??_R0?AUC@@@8	struct C `RTTI Type Descriptor'
??_R0?AUMulti@@@8	struct Multi `RTTI Type Descriptor'
??_R0?AUVB@@@8	struct VB `RTTI Type Descriptor'
??_R13?0A@EA@B@@8	B::`RTTI Base Class Descriptor at (4, -1, 0, 64)'
??_R13?0A@EA@Base2@@8	Base2::`RTTI Base Class Descriptor at (4, -1, 0, 64)'
??_R17?0A@EA@B@@8	B::`RTTI Base Class Descriptor at (8, -1, 0, 64)'
??_R17?0A@EA@Base2@@8	Base2::`RTTI Base Class Descriptor at (8, -1, 0, 64)'
??_R1A@?0A@EA@A@@8	A::`RTTI Base Class Descriptor at (0, -1, 0, 64)'
??_R1A@?0A@EA@B@@8	B::`RTTI Base Class Descriptor at (0, -1, 0, 64)'
??_R1A@?0A@EA@Base1@@8	Base1::`RTTI Base Class Descriptor at (0, -1, 0, 64)'
??_R1A@?0A@EA@Base2@@8	Base2::`RTTI Base Class Descriptor at (0, -1, 0, 64)'
??_R1A@?0A@EA@C@@8	C::`RTTI Base Class Descriptor at (0, -1, 0, 64)'
??_R1A@?0A@EA@Multi@@8	Multi::`RTTI Base Class Descriptor at (0, -1, 0, 64)'
??_R1A@?0A@EA@VB@@8	VB::`RTTI Base Class Descriptor at (0, -1, 0, 64)'
??_R1A@A@3FA@A@@8	A::`RTTI Base Class Descriptor at (0, 0, 4, 80)'
??_R2A@@8	A::`RTTI Base Class Array'
??_R2B@@8	B::`RTTI Base Class Array'
??_R2Base1@@8	Base1::`RTTI Base Class Array'
??_R2Base2@@8	Base2::`RTTI Base Class Array'
??_R2C@@8	C::`RTTI Base Class Array'
??_R2Multi@@8	Multi::`RTTI Base Class Array'
??_R2VB@@8	VB::`RTTI Base Class Array'
??_R3A@@8	A::`RTTI Class Hierarchy Descriptor'
??_R3B@@8	B::`RTTI Class Hierarchy Descriptor'
??_R3Base1@@8	Base1::`RTTI Class Hierarchy Descriptor'
??_R3Base2@@8	Base2::`RTTI Class Hierarchy Descriptor'
??_R3C@@8	C::`RTTI Class Hierarchy Descriptor'
??_R3Multi@@8	Multi::`RTTI Class Hierarchy Descriptor'
??_R3VB@@8	VB::`RTTI Class Hierarchy Descriptor'
??_R4A@@6B@	const A::`RTTI Complete Object Locator'
??_R4B@@6B@	const B::`RTTI Complete Object Locator'
??_R4Base1@@6B@	const Base1::`RTTI Complete Object Locator'
??_R4Base2@@6B@	const Base2::`RTTI Complete Object Locator'
??_R4C@@6BA@@@	const C::`RTTI Complete Object Locator'{for `A'}
??_R4C@@6BB@@@	const C::`RTTI Complete Object Locator'{for `B'}
??_R4Multi@@6BBase1@@@	const Multi::`RTTI Complete Object Locator'{for `Base1'}
??_R4Multi@@6BBase2@@@	const Multi::`RTTI Complete Object Locator'{for `Base2'}
??_R4VB@@6B@	const VB::`RTTI Complete Object Locator'
??REntity@@QAEHHH@Z	public: int __thiscall Entity::operator()(int, int)
??R<lambda_0>@?0??use2@@YAXXZ@QBE?A?<auto>@@H@Z	public: <auto> __thiscall `void __cdecl use2(void)'::`1'::<lambda_0>::operator()(int) const
?s_count@Entity@@2HA	public: static int Entity::s_count
??SEntity@@QBE?AV0@XZ	public: class Entity __thiscall Entity::operator~(void) const
?s_name@Entity@@2PBDB	public: static char const *Entity::s_name
?spriv@Entity@@CAXXZ	private: static void __cdecl Entity::spriv(void)
?sprot@Entity@@KAXXZ	protected: static void __cdecl Entity::sprot(void)
?sum@Op@@QAAHHZZ	public: int __cdecl Op::sum(int, ...)
?table@Op@@2PAHA	public: static int *Op::table
?take_fn@Op@@QAEXP6AXP6AHD@Z@Z@Z	public: void __thiscall Op::take_fn(void (__cdecl *)(int (__cdecl *)(char)))
?take_member@Op@@QAEXPQ1@HP81@BEXH@Z@Z	public: void __thiscall Op::take_member(int Op::*, void (__thiscall Op::*)(int) const)
?think@Entity@@UBEHXZ	public: virtual int __thiscall Entity::think(void) const
??TOp@@QBE?AU0@H@Z	public: struct Op __thiscall Op::operator^(int) const
??_UEntity@@SAPAXI@Z	public: static void * __cdecl Entity::operator new[](unsigned int)
??UOp@@QBE?AU0@H@Z	public: struct Op __thiscall Op::operator|(int) const
?update@Entity@@UAEXM@Z	public: virtual void __thiscall Entity::update(float)
?update@Player@@UAEXM@Z	public: virtual void __thiscall Player::update(float)
?use2@@YAXXZ	void __cdecl use2(void)
?use_all@@YAXXZ	void __cdecl use_all(void)
?use_static_local@@YAHXZ	int __cdecl use_static_local(void)
?value@?$Box@H@@2HA	public: static int Box<int>::value
??_VEntity@@SAXPAX@Z	public: static void __cdecl Entity::operator delete[](void *)
?volatile_m@Entity@@QCEXXZ	public: void __thiscall Entity::volatile_m(void) volatile
??VOp@@QBE_NABU0@@Z	public: bool __thiscall Op::operator&&(struct Op const &) const
?vpriv@Entity@@EAEXXZ	private: virtual void __thiscall Entity::vpriv(void)
?vprot@Entity@@MAEXXZ	protected: virtual void __thiscall Entity::vprot(void)
?w@?$Wrap@UBox@@@@QAEXXZ	public: void __thiscall Wrap<struct Box>::w(void)
??WOp@@QBE_NABU0@@Z	public: bool __thiscall Op::operator||(struct Op const &) const
??XOp@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator*=(int)
??YEntity@@QAEAAV0@H@Z	public: class Entity & __thiscall Entity::operator+=(int)
??ZOp@@QAEAAU0@H@Z	public: struct Op & __thiscall Op::operator-=(int)
?f@?A0x1234@@YAXPAUS@1@@Z	void __cdecl `anonymous namespace'::f(struct 0x1234::S *)
?g@?A0x1234@@YAXPAUS@1@PAU21@@Z	void __cdecl `anonymous namespace'::g(struct 0x1234::S *, struct 0x1234::S *)
??_C@_0BB@ABCDEFGH@hello?5world?6?$AA@	"hello world\\n\\0"...
??_C@_0CK@ABCDEFGH@abcdefghijklmnopqrstuvwxyz012345@	"abcdefghijklmnopqrstuvwxyz012345"...
??_C@_13ABCDEFGH@?$AAa?$AA?$AA@	L"a"
??_C@_0M@ABCDEFGH@tab?7quote?$CC?2?$AA@	"tab\\tquote\\"\\\\"
.?AVFoo@@	class Foo `RTTI Type Descriptor Name'
.?AUBar@ns@@	struct ns::Bar `RTTI Type Descriptor Name'
??_B?1??f@@YAXXZ@51	`void __cdecl f(void)'::`2'::`local static guard'{2}
??_9A@@$BA@AE	[thunk]: __thiscall A::`vcall'{0, {flat}}
??__Eg_e@@YAXXZ	void __cdecl `dynamic initializer for 'g_e''(void)
??__Fg_e@@YAXXZ	void __cdecl `dynamic atexit destructor for 'g_e''(void)
?x@@3PAY01HA	int (*x)[2]
?f@@YAXP8Foo@@AEXXZ@Z	void __cdecl f(void (__thiscall Foo::*)(void))
?f@@YAX$$A6AHH@Z@Z	void __cdecl f(int __cdecl(int))
?f@@YAXAAY01H@Z	void __cdecl f(int (&)[2])
??$f@$$CBH@@YAXXZ	void __cdecl f<int const>(void)
??$f@$$BY01H@@YAXXZ	void __cdecl f<int[2]>(void)
??$f@$$A6AXXZ@@YAXXZ	void __cdecl f<void __cdecl(void)>(void)
?f@@YAXPIAH@Z	void __cdecl f(int *__restrict)
?f@@YAXPFAH@Z	void __cdecl f(int __unaligned *)
?f@@YAXQAHRAHSAH@Z	void __cdecl f(int *const, int *volatile, int *const volatile)
?s@@3_NA	bool s
?f@C@@G3AEXXZ	[thunk]: private: void __thiscall C::f`adjustor{4}'(void)
?f@C@@O3AEXXZ	[thunk]: protected: virtual void __thiscall C::f`adjustor{4}'(void)
"""


def vd(**args):
    return call("value_decode", args)


def xe(**args):
    return call("xbox_exe", args)


class ToolSchemaTests(unittest.TestCase):
    def test_tools_are_small_and_well_formed(self):
        self.assertEqual([t["name"] for t in df.TOOLS], ["value_decode", "xbox_exe"])
        for tool in df.TOOLS:
            self.assertLessEqual(len(json.dumps(tool)), 800, tool["name"])
            self.assertLess(len(tool["description"]), 300)
            self.assertTrue(set(tool["targets"]) <= {"xbox", "x360", "ps3"})
            self.assertEqual(tool["inputSchema"]["required"], ["mode"])

    def test_bad_input_is_a_plain_value_error(self):
        for name, args in (("value_decode", {"mode": "nope"}), ("xbox_exe", {}), ("other", {"mode": "float"}),
                           ("value_decode", {"mode": "float"}), ("value_decode", {"mode": "float", "bits": "zz"}),
                           ("value_decode", {"mode": "float", "value": "1e99999"}),
                           ("value_decode", {"mode": "packed", "format": "short2n"}),
                           ("value_decode", {"mode": "hash"}), ("xbox_exe", {"mode": "kernel"})):
            with self.assertRaises(ValueError):
                call(name, args)


class FloatTests(unittest.TestCase):
    def test_f32_and_f64_match_struct(self):
        rng = random.Random(7)
        for _ in range(3000):
            bits = rng.getrandbits(64)
            d = struct.unpack("<d", struct.pack("<Q", bits))[0]
            if d != d or d in (float("inf"), float("-inf")):
                continue
            value = Fraction(d)
            self.assertEqual(float_decode(bits, "f64")["value"], value)
            self.assertEqual(float_encode(value, "f64", bits >> 63 == 1)[0], bits)
            try:
                f32 = struct.unpack("<I", struct.pack("<f", d))[0]
            except OverflowError:
                continue
            self.assertEqual(float_encode(value, "f32", bits >> 63 == 1)[0], f32, d)
        for _ in range(3000):
            bits = rng.getrandbits(32)
            f = struct.unpack("<f", struct.pack("<I", bits))[0]
            if f == f and abs(f) != float("inf"):
                self.assertEqual(float_decode(bits, "f32")["value"], Fraction(f))

    def test_hand_derived_half_and_x87_bits(self):
        # f16: 1 = 0 01111 0000000000; 65504 = 0 11110 1111111111; 2^-24 = smallest denormal; 0.1 = 0x2e66
        # (0.1 * 2^14 = 1638.4 -> 1638 = 0x666 with the leading bit, exponent -4 + 15 = 11).
        for text, bits in (("1", 0x3C00), ("-2", 0xC000), ("65504", 0x7BFF), ("5.9604644775390625e-8", 0x0001),
                           ("0.1", 0x2E66), ("65520", 0x7C00)):
            self.assertEqual(vd(mode="float", value=text, format="f16")["f16"]["bits"], f"0x{bits:04x}", text)
        # x87: 1 = exponent 0x3fff, mantissa 0x8000000000000000 (integer bit explicit);
        # 0.1 * 2^67 = 14757395258967641292.8 -> 0xcccccccccccccccd, exponent -4 + 16383 = 0x3ffb.
        self.assertEqual(vd(mode="float", value="1", format="x80")["x80"]["bits"], "0x3fff8000000000000000")
        self.assertEqual(vd(mode="float", value="0.1", format="x80")["x80"]["bits"], "0x3ffbcccccccccccccccd")
        self.assertEqual(vd(mode="float", value="-0.1", format="f32")["f32"]["bits"], "0xbdcccccd")

    def test_bits_report(self):
        r = vd(mode="float", bits="0x3dcccccd")
        self.assertEqual((r["format"], r["class"], r["value"]), ("f32", "normal", "0.1"))
        self.assertEqual(r["exact"], "0.100000001490116119384765625")
        self.assertEqual(r["exact_binary"], "0xcccccd * 2^-27")
        self.assertEqual(r["bytes_little"], "cd cc cc 3d")
        self.assertEqual(r["as"]["f64"], "0x3fb99999a0000000 (exact)")
        self.assertEqual(r["as"]["f16"], "0x2e66 (rounded down)")
        self.assertEqual(vd(mode="float", bits="00 00 80 3f", endian="little")["value"], "1")
        self.assertEqual(vd(mode="float", bits="0x3fb999999999999a")["exact"],
                         "0.1000000000000000055511151231257827021181583404541015625")

    def test_classes(self):
        cases = {"0x7f800000": "inf", "0x7fc00000": "qNaN", "0x7f800001": "sNaN", "0x00000001": "denormal",
                 "0x80000000": "zero", "0x7e00": "qNaN", "0x0001": "denormal",
                 "0xffffc000000000000000": "qNaN (x87 'real indefinite', the default NaN)",
                 "0x7fff8000000000000000": "inf", "0x7fff0000000000000000": "pseudo-infinity (invalid on 387+)",
                 "0x00008000000000000000": "pseudo-denormal", "0x3fff0000000000000001": "unnormal (invalid on 387+)",
                 "0x7fffa000000000000000": "sNaN"}
        for bits, cls in cases.items():
            self.assertEqual(vd(mode="float", bits=bits)["class"], cls, bits)
        self.assertEqual(vd(mode="float", bits="0x7fc00000")["note"], "PowerPC default NaN")
        self.assertEqual(vd(mode="float", bits="0xffc00000")["note"], "x86 SSE default NaN")

    def test_values_in_every_format(self):
        r = vd(mode="float", value="0.1")
        self.assertEqual([r[f]["bits"] for f in ("f16", "f32", "f64")], ["0x2e66", "0x3dcccccd", "0x3fb999999999999a"])
        self.assertEqual(r["f32"]["status"], "rounded up")
        self.assertEqual(vd(mode="float", value="0x1.8p3", format="f32")["f32"]["bits"], "0x41400000")
        self.assertEqual(vd(mode="float", value="1e39", format="f32")["f32"]["status"], "overflow to inf")
        self.assertEqual(vd(mode="float", value="-0", format="f64")["f64"]["bits"], "0x8000000000000000")
        self.assertEqual(vd(mode="float", value="-inf", format="f32")["f32"]["bits"], "0xff800000")
        self.assertEqual(vd(mode="float", value="nan", format="f64")["f64"]["bits"], "0x7ff8000000000000")
        self.assertEqual(vd(mode="float", value="1e-50", format="f32")["f32"]["status"], "underflow to zero")

    def test_xbox360_half_variant(self):
        # XNAMath's Xbox 360 half has no inf/NaN: exponent 31 is ordinary, so 0x7fff = (2 - 2^-10) * 2^16.
        self.assertTrue(vd(mode="float", bits="0x7fff")["x360_half"].startswith("131008"))
        # 100000 / 2^16 = 1.52587890625 -> mantissa 0.52587890625 * 1024 = 538.5 -> 538 (ties to even) = 0x21a
        self.assertTrue(vd(mode="float", value="100000", format="f16")["x360_half"].startswith("0x7e1a"))

    @unittest.skipUnless(numpy, "numpy isn't installed")
    def test_half_and_x87_against_numpy(self):
        np = numpy
        rng = random.Random(3)
        for _ in range(1500):
            bits = rng.getrandbits(64)
            d = struct.unpack("<d", struct.pack("<Q", bits))[0]
            if d != d or abs(d) == float("inf"):
                continue
            with np.errstate(over="ignore"):
                half = int(np.array([d]).astype(np.float16).view(np.uint16)[0])
            self.assertEqual(float_encode(Fraction(d), "f16", bits >> 63 == 1)[0], half)
            if np.finfo(np.longdouble).nmant == 63:                        # x87 80-bit long double
                x = int.from_bytes(np.array([d], dtype=np.longdouble).tobytes()[:10], "little")
                self.assertEqual(float_encode(Fraction(d), "x80", bits >> 63 == 1)[0], x)


class PackedTests(unittest.TestCase):
    def test_d3dcolor_both_ways_and_vmx128_model(self):
        from garlic_queue import localtools
        r = vd(mode="packed", format="d3dcolor", bits="0x80ff4000")
        self.assertEqual((r["r"], r["g"], r["b"], r["a"]), (255, 64, 0, 128))
        self.assertEqual(r["float"], [1.0, 0.250980392, 0.0, 0.501960784])
        lanes = localtools.vmx128_eval("vupkd3d_d3dcolor", "0,0,0,0x80ff4000")["hex"]
        self.assertEqual(r["vupkd3d_d3dcolor"], lanes)
        self.assertEqual(vd(mode="packed", format="d3dcolor", value="1, 0.5, 0, 1")["words"], ["0xffff8000"])

    def test_signed_normalized_rules(self):
        r = vd(mode="packed", format="short2n", bits="0x80008001")      # x = -32767, y = -32768
        self.assertEqual(r["raw"], {"x": -32767, "y": -32768})
        self.assertEqual(r["float"], [-1.0, -1.0])                      # both clamp to -1 (D3D10, Xbox 360)
        self.assertEqual(r["if_d3d9_formula"], [-1.0, -1.00003052])     # D3D9's text: c / 32767.0
        r = vd(mode="packed", format="short2n", bits="0x80008001", endian="big")
        self.assertEqual(r["raw"], {"x": -32768, "y": -32767})
        r = vd(mode="packed", format="byte4n", bits="0x7f80817f")
        self.assertEqual(r["raw"], {"x": 127, "y": -127, "z": -128, "w": 127})
        self.assertEqual(r["float"], [1.0, -1.0, -1.0, 1.0])
        self.assertEqual(r["if_no_zero_mode"][2], -1.0)                 # (2c + 1) / 255 with c = -128
        self.assertEqual(vd(mode="packed", format="short2n", value="-1, 1")["words"], ["0x7fff8001"])

    def test_other_formats(self):
        r = vd(mode="packed", format="dec3n", bits="0x0007fe00")         # x = -512, y = 511, z = 0
        self.assertEqual(r["raw"], {"x": -512, "y": 511, "z": 0})
        self.assertEqual(r["float"], [-1.0, 1.0, 0.0])
        self.assertEqual(vd(mode="packed", format="udec3", bits="0xc0300c03")["raw"], {"x": 3, "y": 3, "z": 3})
        self.assertEqual(vd(mode="packed", format="ubyte4n", bits="0xff000080")["float"],
                         [0.501960784, 0.0, 0.0, 1.0])
        self.assertEqual(vd(mode="packed", format="ushort2n", bits="0xffff0000")["float"], [0.0, 1.0])
        r = vd(mode="packed", format="half4", bits="0x3c00c000 0x7bff0001")
        self.assertEqual(r["float"], ["-2", "1", "5.9604644775390625e-8", "65504"])
        self.assertEqual(vd(mode="packed", format="half2", value="1, -2")["words"], ["0xc0003c00"])
        with self.assertRaises(ValueError):
            vd(mode="packed", format="short4n", bits="0x00000000")      # needs two words


class HashTests(unittest.TestCase):
    def test_published_check_values(self):
        # CRC catalogue check values (input "123456789"): reveng.sourceforge.io/crc-catalogue/17plus.htm
        r = vd(mode="hash", value="123456789")
        self.assertEqual((r["crc32"], r["crc32_bzip2"], r["crc32_mpeg2"], r["crc32_jamcrc"]),
                         ("0xcbf43926", "0xfc891918", "0x0376e6e7", "0x340bc6d9"))
        # FNV test vectors from the FNV reference test_fnv.c (inputs "", "a", "b", "foobar")
        fnv = {"": ("0x811c9dc5", "0x811c9dc5", "0xcbf29ce484222325", "0xcbf29ce484222325"),
               "a": ("0x050c5d7e", "0xe40c292c", "0xaf63bd4c8601b7be", "0xaf63dc4c8601ec8c"),
               "b": ("0x050c5d7d", "0xe70c2de5", "0xaf63bd4c8601b7bd", "0xaf63df4c8601f1a5"),
               "foobar": ("0x31f0b262", "0xbf9cf968", "0x340d8765a4dda9c2", "0x85944171f73967e8")}
        for text, want in fnv.items():
            r = vd(mode="hash", value=text)
            self.assertEqual((r["fnv1_32"], r["fnv1a_32"], r["fnv1_64"], r["fnv1a_64"]), want, text)
        # Jenkins one_at_a_time sample values (Wikipedia, "Jenkins hash function")
        self.assertEqual(vd(mode="hash", value="a")["jenkins_oaat"], "0xca2e9442")
        self.assertEqual(vd(mode="hash", value="The quick brown fox jumps over the lazy dog")["jenkins_oaat"],
                         "0x519e91f5")
        # Java String.hashCode, checked with a real JVM: "hello" 99162322, "Hello World" -862545276
        self.assertEqual(vd(mode="hash", value="hello")["java"], "0x05e918d2 (99162322)")
        self.assertEqual(vd(mode="hash", value="Hello World")["java"], "0xcc969a84 (-862545276)")
        # djb2 and sdbm by hand: 5381 * 33 + 97; (5381 * 33) ^ 97; 97 * 65599 + 98
        r = vd(mode="hash", value="a")
        self.assertEqual((r["djb2"], r["djb2_xor"], r["sdbm"]), ("0x0002b606", "0x0002b5c4", "0x00000061"))
        self.assertEqual(vd(mode="hash", value="ab")["sdbm"], "0x00611841")

    def test_options_and_target(self):
        r = vd(mode="hash", value="Textures\\Grass.DDS", lowercase=True, slashes=True)
        self.assertEqual(r["text"], "textures/grass.dds")
        self.assertEqual(vd(mode="hash", value="a", target="0xca2e9442")["matches"], ["jenkins_oaat"])
        self.assertEqual(vd(mode="hash", value="a", target="0x42942eca")["matches"], ["jenkins_oaat (byte-swapped)"])
        self.assertEqual(vd(mode="hash", value="hello", target="99162322")["matches"], ["java"])
        self.assertEqual(vd(mode="hash", value="Hello World", target="-862545276")["matches"], ["java"])
        self.assertIn("fnv1a_64 (low 32 bits)", vd(mode="hash", value="a", target="0x8601ec8c")["matches"])
        self.assertIn("none", vd(mode="hash", value="a", target="0x1")["matches"][0])


class DemangleTests(unittest.TestCase):
    def test_msvc_names_match_llvm_undname(self):
        pairs = [line.split("\t", 1) for line in MSVC_PAIRS.strip().splitlines()]
        self.assertGreater(len(pairs), 250)
        wrong = [(m, want, msvc_demangle(m)[0]) for m, want in pairs if msvc_demangle(m)[0] != want]
        self.assertEqual(wrong, [])

    def test_details_and_partial_answers(self):
        r = vd(mode="demangle", value="?update@Entity@@UAEXM@Z")
        self.assertEqual((r["kind"], r["name"], r["access"], r["virtual"], r["calling_convention"], r["params"]),
                         ("function", "Entity::update", "public", True, "__thiscall", ["float"]))
        r = vd(mode="demangle", value="?s_count@Entity@@2HA")
        self.assertEqual((r["kind"], r["type"]), ("variable", "int"))
        r = vd(mode="demangle", value="?broken@Foo@@QAEH")
        self.assertEqual((r["demangled"], r["complete"], r["partial"]), (None, False, "Foo::broken"))
        self.assertTrue(r["note"].startswith("partly decoded"))
        r = vd(mode="demangle", value="??@a6a285da2eea70dba6b578022be61d81@")
        self.assertIn("MD5", r["note"])

    def test_c_names_and_constants(self):
        self.assertEqual(vd(mode="demangle", value="_c_std@8")["demangled"], "c_std (__stdcall, 8 bytes of arguments)")
        self.assertEqual(vd(mode="demangle", value="@c_fast@4")["demangled"], "c_fast (__fastcall, 4 bytes of arguments)")
        self.assertEqual(vd(mode="demangle", value="_c_func")["demangled"], "c_func")
        self.assertEqual(vd(mode="demangle", value="__real@3f800000")["demangled"], "f32 constant 1")
        self.assertEqual(vd(mode="demangle", value="__imp_?imported@@YAXH@Z")["demangled"],
                         "import pointer (__imp_) to void __cdecl imported(int)")
        self.assertEqual(vd(mode="demangle", value="plain")["scheme"], "none")

    def test_itanium_uses_cxxfilt_or_says_why_not(self):
        with mock.patch.object(df.shutil, "which", return_value=None):
            r = vd(mode="demangle", value="_Z3fooi")
        self.assertIsNone(r["demangled"])
        self.assertIn("c++filt isn't on PATH", r["note"])
        fake = mock.Mock(returncode=0, stdout="foo(int)\n")
        with mock.patch.object(df.shutil, "which", return_value="/usr/bin/c++filt"), \
                mock.patch.object(df.subprocess, "run", return_value=fake) as run:
            r = vd(mode="demangle", value="_Z3fooi")
        self.assertEqual(r["demangled"], "foo(int)")
        self.assertEqual(run.call_args[0][0], ["/usr/bin/c++filt", "_Z3fooi"])
        self.assertEqual(run.call_args[1]["timeout"], 10)
        with self.assertRaises(ValueError):
            vd(mode="demangle", value="_Z3foo; rm -rf x")

    @unittest.skipUnless(shutil.which("c++filt"), "c++filt isn't installed")
    def test_real_cxxfilt(self):
        self.assertEqual(vd(mode="demangle", value="_ZN4game6Player6updateEf")["demangled"],
                         "game::Player::update(float)")


# --------------------------------------------------------------------------- synthetic executables
RETAIL_EP, RETAIL_KT = 0xA8FC57AB, 0x5B6D40B6
DEBUG_EP, DEBUG_KT = 0x94859D4B, 0xEFB1F152


def make_xbe(ep_key=RETAIL_EP, kt_key=RETAIL_KT, headers_size=0x1000):
    """A tiny XBE: headers at 0x10000, .text at 0x11000 and .rdata (with the kernel thunk table) at 0x12000."""
    base = 0x10000
    data = bytearray(0x3000)
    struct.pack_into("<4s", data, 0, b"XBEH")
    struct.pack_into("<IIIIIIII", data, 0x104, base, headers_size, 0x3000, 0x178, 1000000000, base + 0x200, 2,
                     base + 0x300)
    struct.pack_into("<I", data, 0x128, 0x11000 ^ ep_key)
    struct.pack_into("<I", data, 0x150, base + 0x400)
    struct.pack_into("<I", data, 0x158, 0x12000 ^ kt_key)
    struct.pack_into("<II", data, 0x160, 1, base + 0x500)
    struct.pack_into("<III", data, 0x200, 0x1D0, 1000000000, 0x4D530002)
    data[0x20C:0x20C + 18] = "Test Game".encode("utf-16-le")
    struct.pack_into("<I", data, 0x2A0, 1)                       # region: North America
    for i, (flags, va, raw, rsize, name) in enumerate(((6, 0x11000, 0x1000, 0x1000, 0x380),
                                                       (2, 0x12000, 0x2000, 0x800, 0x388))):
        struct.pack_into("<IIIIII", data, 0x300 + 0x38 * i, flags, va, 0x1000, raw, rsize, base + name)
    data[0x380:0x386] = b".text\0"
    data[0x388:0x38F] = b".rdata\0"
    data[0x400:0x409] = b"game.exe\0"
    data[0x500:0x508] = b"XAPILIB\0"
    struct.pack_into("<HHHH", data, 0x508, 1, 0, 5849, 0)
    struct.pack_into("<III", data, 0x2000, 0x80000000 | 49, 0x80000000 | 190, 0)
    return bytes(data)


def make_xex():
    """A tiny XEX2 header (big-endian): eight optional headers and a security info block."""
    data = bytearray(0x600)
    headers = [(0x00010100, 0x82000400), (0x00010201, 0x82000000), (0x00020200, 0x40000), (0x000183FF, 0x300),
               (0x00040006, 0x340), (0x000103FF, 0x360), (0x000003FF, 0x3A0), (0x00020104, 0x3B0)]
    struct.pack_into(">4sIIIII", data, 0, b"XEX2", 1, 0x600, 0, 0x400, len(headers))
    for i, (key, value) in enumerate(headers):
        struct.pack_into(">II", data, 0x18 + 8 * i, key, value)
    struct.pack_into(">I", data, 0x300, 0x10)
    data[0x304:0x310] = b"default.exe\0"
    struct.pack_into(">IIII4BI", data, 0x340, 0x11223344, 0x20013400, 0, 0x41560001, 0, 0, 1, 1, 0)
    struct.pack_into(">III", data, 0x360, 0x24, 0x18, 2)
    data[0x36C:0x384] = b"xboxkrnl.exe\0xam.xex\0\0\0\0"
    struct.pack_into(">IHH", data, 0x3A0, 8, 1, 2)
    struct.pack_into(">IIII", data, 0x3B0, 64, 0x82100000, 0x20, 0x10)
    struct.pack_into(">II", data, 0x400, 0x184, 0x100000)
    struct.pack_into(">I", data, 0x510, 0x82000000)
    struct.pack_into(">III", data, 0x578, 0xFFFFFFFF, 0x1, 3)
    return bytes(data)


class XboxExeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="decomp-formats-test-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def write(self, name, data):
        path = os.path.join(self.folder, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_xbe_header_retail(self):
        r = xe(mode="header", path=self.write("t.xbe", make_xbe()))
        self.assertEqual((r["format"], r["base"], r["key"], r["entry"], r["kernel_thunk"]),
                         ("xbe", "0x00010000", "retail", "0x00011000", "0x00012000"))
        self.assertEqual((r["title"], r["title_id"], r["region"]), ("Test Game", "0x4d530002 (MS-002)", "North America"))
        self.assertEqual(r["debug_file_name"], "game.exe")
        self.assertEqual(r["libraries"], ["XAPILIB 1.0.5849"])
        self.assertEqual([s["name"] for s in r["sections"]], [".text", ".rdata"])
        self.assertEqual(r["sections"][0]["flags"], "preload,exec")
        self.assertEqual(r["kernel_imports"], ["49 HalReturnToFirmware", "190 NtCreateFile"])

    def test_xbe_header_debug_and_chihiro_keys(self):
        self.assertEqual(xe(mode="header", path=self.write("d.xbe", make_xbe(DEBUG_EP, DEBUG_KT)))["key"], "debug")
        r = xe(mode="header", path=self.write("c.xbe", make_xbe(0x40B5C16E, 0x2290059D)))
        self.assertEqual((r["key"], r["entry"]), ("chihiro", "0x00011000"))

    def test_bad_files(self):
        with self.assertRaisesRegex(ValueError, "no XBEH marker"):
            xe(mode="header", path=self.write("x.bin", b"MZ" + bytes(600)))
        with self.assertRaisesRegex(ValueError, "16 MiB"):
            xe(mode="header", path=self.write("big.xbe", make_xbe(headers_size=64 << 20)))
        with self.assertRaisesRegex(ValueError, "only"):
            xe(mode="header", path=self.write("short.xbe", make_xbe(headers_size=0x8000)))
        with self.assertRaisesRegex(ValueError, "no such file"):
            xe(mode="header", path=os.path.join(self.folder, "missing.xbe"))

    def test_xex_header(self):
        r = xe(mode="header", path=self.write("t.xex", make_xex()))
        self.assertEqual((r["format"], r["module_flags"]), ("xex2", "0x1 (title)"))
        by_name = {h["name"]: h for h in r["optional_headers"]}
        self.assertEqual(by_name["entry point"]["value"], "0x82000400")
        self.assertEqual(by_name["image base address"]["value"], "0x82000000")
        self.assertEqual(by_name["default stack size"]["value"], "0x40000")
        self.assertEqual(by_name["original PE name"]["text"], "default.exe")
        self.assertEqual(by_name["import libraries"]["libraries"], ["xboxkrnl.exe", "xam.xex"])
        info = by_name["execution info"]
        self.assertEqual((info["title_id"], info["media_id"], info["version"], info["disc"]),
                         ("0x41560001", "0x11223344", "2.0.308.0", "1/1"))
        self.assertEqual((by_name["file format info"]["encryption"], by_name["file format info"]["compression"]),
                         ("encrypted", "LZX (normal)"))
        self.assertEqual(by_name["TLS info"]["slot_count"], 64)
        self.assertEqual(r["security"]["load_address"], "0x82000000")
        self.assertEqual(r["security"]["page_descriptors"], 3)

    def test_xor_mode(self):
        r = xe(mode="xor", entry=hex(0x11000 ^ RETAIL_EP), thunk=hex(0x12000 ^ RETAIL_KT))
        self.assertEqual(r["plausible"], ["retail"])
        self.assertEqual(r["keys"]["retail"]["entry"], "0x00011000")
        r = xe(mode="xor", entry=hex(0x2B000 ^ DEBUG_EP))
        self.assertEqual(r["plausible"], ["debug"])
        with self.assertRaises(ValueError):
            xe(mode="xor")

    def test_addr_mode(self):
        path = self.write("t.xbe", make_xbe())
        self.assertEqual(xe(mode="addr", path=path, address="0x11010")["file_offset"], "0x1010")
        self.assertEqual(xe(mode="addr", path=path, address="0x10104")["in"], "XBE headers")
        r = xe(mode="addr", path=path, address="0x12900")
        self.assertIsNone(r["file_offset"])
        self.assertIn("zero-filled", r["note"])
        self.assertEqual(xe(mode="addr", path=path, offset="0x2004")["address"], "0x00012004")
        self.assertIsNone(xe(mode="addr", path=path, address="0x90000")["file_offset"])
        with self.assertRaisesRegex(ValueError, "XBE files only"):
            xe(mode="addr", path=self.write("t.xex", make_xex()), address="0x82000000")

    def test_kernel_mode(self):
        table = df._kernel_table()
        self.assertEqual(sorted(table)[:366], list(range(1, 367)))     # no gaps in the agreed range
        self.assertEqual(xe(mode="kernel", query="1")["name"], "AvGetSavedDataAddress")
        self.assertEqual(xe(mode="kernel", query="0x80000031")["name"], "HalReturnToFirmware")
        self.assertEqual(xe(mode="kernel", query="366")["name"], "HalWriteSMCScratchRegister")
        r = xe(mode="kernel", query="ntcreatefile")
        self.assertEqual((r["ordinal"], r["name"], r["thunk_value"]), (190, "NtCreateFile", "0x800000be"))
        r = xe(mode="kernel", query="CreateFile")
        self.assertEqual(r["containing"], ["66 IoCreateFile", "190 NtCreateFile"])
        self.assertIsNone(xe(mode="kernel", query="368")["name"])
        own = self.write("x360.tsv", b"# test table\n1\tDbgBreakPoint\n0x10\tKeTest\n")
        self.assertEqual(xe(mode="kernel", query="16", table=own)["name"], "KeTest")


if __name__ == "__main__":
    unittest.main()
