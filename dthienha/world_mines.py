"""Bộ sinh mỏ tài nguyên xác định trên Sơn Hà Đồ (khớp bundle play-UDOGVGUW.js).

Dùng lại chuỗi địa hình RLE 512×512 (`$b`) và thuật toán `Hn`, `N6`, `Bp`, `xb`
để tìm mỏ gần **Thành trì** chính và đánh giá khoảng trống mở thành 3×3 mà không cần
tải thêm tệp ngoài.
"""

import base64
import math
import threading
from typing import Any, Optional

from .catalog import MINE_RESOURCE_TYPES, WORLD_MAP_SIZE

_SECTOR_SIZE = 32
_SECTORS_PER_AXIS = WORLD_MAP_SIZE // _SECTOR_SIZE  # 16
_NODE_STRIDE = 65536
_WATER_GRID_STEP = 9
_LAND_MINE_TYPES: tuple[int, ...] = (0, 1, 2, 3, 3)  # q6 in bundle
_MAX_MINE_TIER = 5
_TERRAIN_SIZE = WORLD_MAP_SIZE * WORLD_MAP_SIZE

TERRAIN_RLE_B64: str = (
    "kvn5+fkR+qrTTJPi+fk5Mlg6+Pj42JL5+fn5Efqq40yD4vn5OTJYOvj4+NiS+fn5+RH6sutMa+L5+UEyWDr4+PjYkvn5+fkZ+qrz"
    "TGPi+flBMlg6+Pj42JL5+fn5Gfqq+wNMU9r5+UkyWDr4+PjYkvn5+fkhMjH6MvsTTEPS+flRMmAy+Pj42JL5+fn5KSJB+ir7I0wz"
    "yvn5WTJgMvj4+NiS+fn5+SkaUfoq+yNUI8L5+WEyYDL4+PjYkvn5+fmh+ir7M0wbuvn5aTJgMvj4+NiS+fn5+aH6KvtDTAu6+flh"
    "ADJgMvj4+NiK+fn5+bH6GvtTVLL5+Wk6YDL4+PjYivn5+fmp+iL7Y1Si+flpOlg6+Pj42IrpOPn5+Xn6IvtzVIr5+WlKUDr4+PjY"
    "ktFg+fn5Yfoa+4NUgvn5aUpQMvj4+OCasYj5+flR+hr7k1Rq+flpWkgq+Pj46KqBsPn5+VH6AvuzVEr52TpBclAa+Pj48LpZyPn5"
    "+VHa+9sCVDL54foK+Pj4+GDaMdD5+flRqvv7AxpU+XEiYfoi+Pj4+FDqGdj5+flRivv7IypM+UlSSfpa+Pj4+CDyAej5+flZcvv7"
    "KzpU+SFyOfpi+Pj4+CD64Pn5+WFq+/szSlTZsjH6Yvj4+Pgg+gLY+UkQ+flq+/szWkyx2iH6cvj4+PgY+gLY+Tkw+eli+/szWglU"
    "kfIR+nr4+Pj4GPoK0PkpUPnRavv7M1oZTHn6+pr4ECn4+ND6CtBpIIlg+cFy+/szUilUYfr6ovgIOfj4yPoS2ElAcXD5sXr7+zNK"
    "QUxR+vqy+AA5+PjI+hLgMWBZiPmZgvv7M0JZTDn6+rr4Sfj4wPoa+IBRkPmJivv7M0JhTCH6+sr4Ufj4uJooSviIQZi5ALmS+/sz"
    "OnlMAfr64vBZ+PiwikBC+JAxqBGoqZL7+0MygUz6+urgafj4qIJQOvigGfiAmZr7+0MyiUz6+urYeQga+Phoelg6+Pj4QKGa+/tD"
    "KqFM+vra0JEa+PhoemAy+Pj4QKGa+/tDKqEATPr62siJKvj4YHpgMvj4+EChmvv7QyqZEFT6+srAkSr48GkRYmAy+Pj4QKGa+/tD"
    "KpkQCkz6+sLAkSr46HEZWmAy+Pj4QKGa+/tDKpEYEkz6+rq4mSr46HEpQnAa+PiQAbChmvv7QyqRGBpU+vqquJkq+OhxMTr4+Pgo"
    "AbChmvv7OzIQeRgiVPr6qrCZKvjocSkIMvj4+OiZovv7OzIYaSAqVPr6oqihKvjocSkIMvj4+OiZovv7OzIYaSAyVBIb+vpqoKEq"
    "SCr4YHkpECr4+PjomZr7+zs6IGEgOlw7+vpSoKkiQEL4UHkpECL4+Pj4iaL7+zM6KFkwOlxL+vo6oKkiQEL4UHkpGBr4+Pj4iZr7"
    "+zNCKFE4QlxT+voymKkiQEr4QIEpGBr4+Pj4AHma+/szSjA5SEpcQ/r6OpipIjhS+DiJKRga+Pj4+Ahxmvv7A3pAGVhSXBv6+lqQ"
    "sSI4UvgwkTEQEvj4+PgYaZr7+4LAWlz6+nKQsSI4WvgokTH4+Pj4UGGi++uKwFpk+vpyiKkyMFr4IJkx+Pj4+FhRsvvjishaZPr6"
    "aoihADogYvggmTH4+Pj4YEm6+9uS0FJk+vpigKEIyvgYoTH4+Pj4aEHC+9Oa0FJk+vpieJkQyvgYoTH4+Pj4cDnKqyrrqshKbPr6"
    "WnCZGNL4EKEx+Pj4+HA50ps647rASmT6+mJomRjS+BChMfj4+Ph4KdqbQtvKsFJk+vpaaJkY2vgAqSn4+Pj4gCnii1rD2rBKbPr6"
    "UmiRIOL4qSn4+Pj4gCnii2Kz4rBSZPr6WmCRGPLwqSn4+Pj4gCHqi3KTeglqqFpk+vpSaIkY+uipIfj4+PiIIeqDqkuKEWqwUmT6"
    "+lJoiRj66KkZ+Pj4+JAh6nv6iiFiAahaZPr6SnhxIPoC4KkJ+Pj4+Jgx4nP6kiFiEZhaZPr6SohZIPoS2JEQ+Pj4+Kg5+vriMVoh"
    "iGJk+vpCsBk4+iLIaTgK+Pj4+Jg5+vriMVIxiFpk+vpC+BD6KrhhSBL4+Pj4iEn6+tJBSjmASghskin6cvgQUhiyuFlQGvj4qBn4"
    "sFF6M/r6EkFCSXhCGGQRcjn6avgQQkCisFlQGvj4qBn4sFliQ/r6Ekk6SXgyKGQZYkn6WhH4QmCKeBoIWVgi+PiYKfioWWJL+voK"
    "USpRgCI4ZBlSUfpaGfBCaIpgOllYIvj4mCn4sFFaU/pqGXJhGlmAIjhkIUpR+loh6EKIalhCWVgi+PigGfi4UVpT+mohamEaWYAa"
    "QGQhSlH6WingQohqWEpRWCL4+KAZ+MBJWkv6ailqYRpZgBpAZCFKUfpaMdhCcIpIUlFYIvj4+PiYKQhaS/pyIWppCmGAGkBkGVpJ"
    "+mIx0EJokkhaSVgi+Pj4+NhiO/qCEXrZgBJQZBFiQfpiOdAyaJpAYklYIvj4+PjYYjP6+iLRkAJYZAlqQfpiQcgyYKI4ckFYIvj4"
    "+PjYaiP6+lqh+GQJckH6YknIGmCqMHpJUCr4+Pj4yHIb+vqCgfhkAYph+jJh+DD6ckEQIhBC+Pj4+KiCC/r6knH4AGQBoln6Kmn4"
    "EIooykE6CABa+Pj4+Hj6+vo6cSh6UGQBqmH6GnH4kjDSKVIAGEr4+Pj4YPr6+lJhGJpIZLJxUimCediiMfpiACBC+Pj4+GD6ShP6"
    "8iH6QGSykQpZgnHQsin6aiBC+Pj4+Fj6SiP6+voaOGSq+RFygcDCGfpyKDr4+Pj4YPo6M/r6+howZKr5EXKBuPr6Yjgi+Pj4+Gj6"
    "OjP6+voiKFyq+SFiibD6+mpIAvj4+PiI+iJD+vr6KhhckvlBSpmg+vp6+Pj4+PD6ClP6+vo6ZIL5WTKpiPr6kvj4+Pj4ggtiY/r6"
    "+jJkcvn5WWD6+rL4+Pj4+AByKzKD+vr6KmRa+flxSPr6yvj4+Pj4AHL7Qgv6+sJkQvn5kTj6+tL4+Pj4+ABq+2P6+rpcOvn5qSj6"
    "+koLevj4+Pj4AGr7a/r6qmQy+fnBEPr6OjNq+Pj4QHn4OGr7w/r6UmQywQL5+Qj6+jJDYvj4+Cih+Chq+8v6MhP6ZDL5+dH6qiNi"
    "Q2L4+PggqfgoavvT+nu6ZDr5+cn6qjNSU1r4+PggqfgocvvL2suKZDr5+cn6qkM6Y1L4+Pggqfgoevu7yuuCZEL5+WlQ+qJTMmNS"
    "+Pj4IKn4KIL7q8L7A3JkSvn5WWj6kmMic0r4+PgomfgwivuTuvsrYmRS+flJcPqCexKDOgP4+PhQafg4mvtzqvtjSlxi+fk5gPpy"
    "+zMSG/j4+JAZ+Eiy+1Oi+7MCZGr5+TEIOjD6UvuL+Pj4+PgAuvtLmvvDXHL5+SkIUiD6Ovuj+Pj4+PgIuvs7ovu7ZHr5+SEAWij6"
    "Kvur+Pj4+PgIwvszmvvDXIr5+REIWij6Kvur+Pj4+PgIwvszmvvDXIr5+REIYiD6Kvur+Pj4+PgIwvs7ivvDXIr5+REQYhj6Kvuz"
    "+Pj4+PgIuvtDkvu7XIr5+REQagj6Mvuz+Pj4+PgIuvtLkvurXJL5+QkY+rL7s/j4yAn4+DCq+2OK+6Nckvn5CSD6ovu7+PjIEfj4"
    "MKL7c4r7i1wDkvn5ATD6kvvD+PjQAfj4QJL7i4r7c2QDkvlJKHlI+nL70/j4+Pj4KIL7o5L7W1wTivk5QHFo+gr7+xv4+Pj4+DB6"
    "+6Oi+0NcG4r5MVhZePrTIvsj+Pj4+PgwevujulMym1wbivkpaEmI6tMy+xv4+Pj4+Dh6+6PCK1KLXCOK+SF4QYjywzr7G/j4+Pj4"
    "ECGC+5v6UntkI5L5GYApmPK7SvsT+Pj4+PgAMYr7k/pac1wjovkJmBGg+gKrSvsT+Pj4+OhJmjMS+zP6WmtcM6L5Afhg+gqbQvsb"
    "+Pj4+Nhh8vsb+mpTClwzuun4YPoyc0L7Gzn4+Pj4kGn6+xP6ejMSXDvayfhg+mo7QvsbQfj4+PiAcfoC+wP6ymRD+gKR+HD6ehtC"
    "+yNJ+Pj4+HCB+gLb+upcW/oKefhw+sr7O0n4+Pj4cIH6CpP6+iJce/oCafhw+rL7U1H4+Pj4aIH6ElP6+lpcAov6UfiA+qL7W1H4"
    "+Pj4YJH6Ejv6+mJcCpvySfiA+qL7W1H4+Pj4YJH6Giv6+mJkEqPqOfiI+qL7W0n4+Pj4aJH6Kgv6+nJcGrPiIfig+qL7U0n4+Pj4"
    "aJH6+vqqXCq72hH4qPqi+1NB+Pj4+GiZ+vr6qlxKo9oB+LD6qvtLQfj4+Phoofr6+hpJKlxio9L4uPqq+0M5+Pj4+HCh+vr6gRJc"
    "wlPK+Lj6svszOfj4+Phwqfr60qkCXNprqvjQ+qL7Izn4+Pj4cLn6+pLhVOp7mvjg+pL7GzlYKvj4+ODR+vpqAOFc8nua+Oj6ivsT"
    "MVBC+OgZ+Mjx+nojmgjhVPoCe5r46PqC+xMxUEr44CH4wPkB+mojkhjRXAH6Anua+Oj6gvsLOUBa+NAp+MD5Kfo6K4og0VQJ+gp7"
    "kvjo+oL7CzlAWvjQKfjA+SkA+jojgijRVBH6Anua+Oj6evsLOUBa+NAp+MD5KQhyIJIjgjDBVCH6AnOa+PD6cvsLOUBa+NAp+MD5"
    "MQBqOIoTgjjBVCH6Eluq+PD6avsLOUBa+NAh+Mj5MQBiSPoiOLlUKfoaS8r44Ppq+wM5QFL42CH4yPkRAhFiUPoiQLFUMfoaO/r4"
    "0PpS+wM5SEr42CH4yPkBilj6IkihVDn6KiP6CvjoAfoy+zlISvjYGfiIUumCaPoaUKFUQfoqE/oa+OAR+irzOUhC+OAZ+EiqyXKA"
    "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"
    "siFIqWoxVMn4QEyhsPqi+fn5+dFMUPtzcjuiIVjRSiFU0fhIAUypmPqa+fn5+clMYPtzcjuKoNFKEUzp+EARTLGA+pr5+fn5uUxw"
    "+3NyM4qwyVIBTPkB+DAhRMlg+pL5+fn5sUyA+3NyM3rAyVJM+RH4MClE0Uj6ivn5+fmxRJD7a4Ircti5Skz5KfggOUTZMPqK+fn5"
    "+aFEoPsryht64KlKTPlJ+BBBRNEg+or5+fn5mUSw+xP6evgIcVpM+Wn4AEk80Rj6gvn5+fmZPMD7C/qC+CBBakz5gfBRRMEY+noA"
    "+fn5+Yk80Pv6ivg4IXJU+YnwWUS5EPp6GPn5+flhRNjz+pL4QAl6VPmR8Gk8QQpZCPp6WPn5+fkJEDzo4/qi+ECCVAL5kfB5PDES"
    "UQj6emD5+fnxEDz4w/rC+DCKVBr5geiJPCEaUQj6cmj5+fnxCDz4AKv62vgokkxC+VnooTwRIkkA+npw+fn54QA8+BCj+uL4IJJU"
    "ivkR4Lk0CSpBAPp6aPn5+eE8+CCb+uL4KIpUovngyTwqQXoY2nD5+fnZPPgok/rq+CCSTLLx2OE8IjF6KNJw+fn5yTz4OJPCAPoa"
    "+CCKVLrh2PE8IiGCMMJJGPn5+dE8+ECL+ur4MHpUytnQ+Qk8ukC6+fn5+TE8CfhAi/rq+DB6VNLR0PkRPLJAsvn5+fkxNCH4OIP6"
    "6vg4clT6scj5GQo8mkiy+fn5+SE8Kfg4e/rq+EhqVPoqedD5ESI0kkiq+fn5+SE0Ofg4c/oqIIr4YFpU+jpx0PkRKjx6UKr5+fn5"
    "ETxJ+DBr+io4avh4UlT6QmnQ+QlCNHJQovn5+fkRNFn4MApL+jpAUviIUkz6SmnQ+QlKPFpYkvn5+fkRPGH4MCIr+jpQOvigQlT6"
    "SlkCAdD5CVo0Smh6+fn5+Rk0afg4+pJQOvigQlT6SkkiyPkBajwqeHL5+fn5ETxx+Dj6mkg6+KBCVPpSOTqw+Ql6NBKIavn5+fkJ"
    "PHn4QPqaSDL4qEJM+loxUqD5EXo8mFr5+fn5CTx5+Ej6mkgy+Kg6VPpqEWqY+RGKNJBK+fn5+Qk8cfhg+ppIKviwOlT68pD5GZI8"
    "iDII+fn5+QE8Kfiw+qJAIvi4OlT62qj5GaI8kAIo+fn56Twp+MD6qigi+Mg6VPq6wPkpihA8wPn5+eE0KfjQ+vL42DpU+qrQ+TFy"
    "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"
    "Q0rA+fkh+Phg6vu7s+JQKiAiKElwgWjas0QS+0NKuPn5Kfj4WPr7s7PiULI5gHFI6tNEAvtLSrj5+Sn4+FD6Avuzs+JI4hGAaTD6"
    "60T7Q1Kw+fkx+PhQ+gL7s7PqOPIBkGEg+gL7RPs7UrD5+TH4+Ej6Cvuzs/Ig+gKYWRj6EvsDTPsrSrD5+UH4+ED6Cvuzu/r6GqBJ"
    "GPoa+xNE+xtSoPn5Ufj4QPoK+7PD+voSsCkg+iL7G0T7E1KY+flh+PhA+gL7s8v6+gr4CPoq+xtM+wNSiPn5efj4QPr7s9P6+gL4"
    "APoy+yNM+1KA+fmJ+PhA8vuz6/ri+AD6Oisyw0zzWnBpCPn5Ifj4QNr7u/sL+sLw+kobUrtM61pwYSD5+SH4+DjS+7v7a/pa8Ppa"
    "C2K7TONaaGEw+fkh+PhAwvu7+4v6Ouj64rtU01poYTj5+Rn4+Ei6+7v7+yua6Kob+hq7VMNiaFlI+fkZ+PhIqvvD+/s7iuCiM/oS"
    "w1S7YmhZSPn5Gfj4SKr7w/v7Q4LYojv6EstUs2JoWVD5+RH4+FCi+8P7+0uC0JpL+grTVKNicFlQ+fkR+PhIsvu7+/tbesCaW/oC"
    "21STanBZUPn5Cfj4ULL7u/v7Y3q4kmP661SDanhRYPn5Afj4SML7s/v7a3qoinP681RzaoBRYPn5+PhA8iMq+zv7+3OCmHKL+vtU"
    "Y2qIUWj58fj4OPpq+yP7+3uCiGqj8vsDTFtqkFFw+eH4+DD6ivsT+/uDgoBiq+r7E0xLaphRiPnJ+Pgw+pr7A/v7i3p4YrPq+xtM"
    "Q2KgUbj5kfj4MPqy8/v7i4JoarPq+yNMM2qoQej5afj4MPq66/v7k4JgarPq+ytMK2KwOfgQ+Un4+DD6wuP7+5OKUGq76vszRCti"
    "uCn4KPk5+Pgw+srb+/ubglBqu+r7O0QjYsAZ+Dj5Kfj4OPrK2/v7m3pYasPi+ztMG2L4+CD5Kfj4OPrC4/v7m3JgasPi+0NME2L4"
    "+Cj5Ifj4OPq66/v7o2Joasva+0tMA2r4+Cj5Ifj4OPqy8/v7o1pwcsvS+1NEA3L4+CD5Gfj4QPqq+/v7o1KAatvC+1tEevj4GPkR"
    "+PhI+qL7A/v7o1KAcuOq+2NMivj4APkB+PhY+pr7C/v7o1KAgtui+2tEmvj48fj4aPqK+xP7+6NSgJrDmvt7RJL4+BDR+Phw+oL7"
    "G/v7o0qIqruK+4NMkvj4QJH4+ID6evsb+/ujUoCys4L7k0yK+MAZYIH4+Ij6evsb+/ujUoC6q3r7o0SK+LgpYHn4+JD6etsKI/uj"
    "IstagLqzavurTIL4uClocfj4mPp6wyIb+5sys2qAwqta+8NEgvi4IXBp+Piw+nqrMhP7k0KTinjSm0r700xyAfi4IXhh+PjQ+nKD"
    "Sgv7k0pzumjSoxr7+0xiCfi4IXhh+Pj4GjD6ygv7i1pL8lDy+/ujTGIJ+LgheGH4+Phg+sID+4NyI/oaQPpS+/tLTFIR+MAZeGH4"
    "+Pho+sL7e/rCQPpa+/tDTFIR+MARgGH4+Phw+rr7c/rSOPpa+/tLTEIZ+MAZcHH4+Phw+rK7+vqKOPpa+/tLVDoh+LgZcHH4+Phw"
    "+rJT+vr6MPpa+/tLVDoh+LgZcHn4+Phw+qpT+vr6MPpS+/tbVDIp+KgpaIH4+Pho+qpb+vryMPpS+zsa+1Q6CCkgQfggKWCR+Pj4"
    "aPqia/r66ij6SvszQuNUOhCZ+BgxWKH4+PhY+qJz+vrqGPpC+zNq01Q6CKH4CDlQsfj4+FD6onv6+vr6Qvs7irNUOhCZ+AhBSLn4"
    "+PhQ+pp7+vr6+jr7O7KTXDIQmfgASUjB+Pj4SPqae/r6+voy+0PCi1Q6EJH4AFFAwfj4+FD6koP6+jIA+ur7Q9J7XDIYifgAUTjJ"
    "+Pj4UPqSg/r6Khj60vtL2nNcMkhZ+ABROMH4+Phg+oqD+voiIPrS+0vic1QyWEn4AFE4ufj4+HD6goP6+iIg+tL7S+prXCpoMfgI"
    "UTip+Pj4gPqCe/r6KiD60vtL6mtcKngh+BBJMKn4+PiQ+np7+voyEPra+0Pya1wq+MBBKKn4+Pig+nJ7+vr6+jL7O/JzVCr4yDkg"
    "qfj4+LD6anv6+vpCIcL7O+p7XBr4UElI8fj4+Lj6YoP6+voqQbL7O+p7XBrgyUDh+Pj4yPpag/r6+iKxSvsz6otUEtjhOOH4SDn4"
    "+Dj6WoP6+voayUL7K+KTVBLQ+Rjx+Dhh+Pgg+lqD+vr6GtE6+yvik1wC0Pn5GXgZiKn46Ppag/r6+hLhMvsj4ksyE1wC0Pn5GWhB"
    "aNn4wPpag/r6+hLhMvsj2ktaVALI+fkhYFlQ+Xn4KPpai/r6+grhMvsj2kNiVALI+fkhWHE4+eHI+lqL+vr6Ctk6+yvSQ2Jc0Pn5"
    "GVCBKPn5sPpig/r6+hrJQvsr4itqXND5+RlAqQD5+RGo+mKD+vr6IlE6EVr7M/qCVND5+RFA+fnZoPpig/r6+ioxyvs7+npUAsj5"
    "ecj5+fGY+mKD+vr6Ogni+0P6clQKyPlpuPn5+RGQ+mJ7+vr6+kL7Q/pqVBLA+WG4+fn5IYj6KjB7+vr6+kL7U/piVBK4+WG4+fn5"
    "KXj6Kjhz+vr6+lL7U/paVBqw+WGw+fn5OXD6IkBz+vr6+lL7W/pSVCKo+WGw+fn5QWD6IkhzihP6khj6+vtb+lJMIqj5YbD5+flJ"
    "SPoySHN6O/pyIPr6+2P6SkwioPlpsPn5+VE4+jJQCmN6Q/pqKPrq+3P6QlQaoPlpqPn5+WEw+jJQElt6Q/pqIPry+3P6QlQamPlx"
    "qPn5+Wkg+jpQGlOCK/qCGPqqAzr7c/pKTCKQ+XGg+fn5cRj6QlAiS/r6+voKCzL7a/pCCEwiiPl5mPn5+YEI+kpQKkP6+vr6Uvtb"
    "+koQTCKA+YGQ+fn5iQj6SlAqQ/r6+vpS+1P6SiBMInD5gZj5+fmJAPpSUCpD+vr6+lL7S/pSIEwqYPmJiPn5+Zn6YkgqQ/pqQfr6"
    "mvtL+lIgTDJQ+ZGA+fn5mfpqSDI7+kqh+vpa+0v6SihUMkD5mXD5+fmh+nJIMjv6Qrn6+kr7S/pKMExCMPmZYPn5+VkYMfpySDJD"
    "+jq5+vpK+0v6SjBMUhj5oWD5+flRKCH6ekgyO/pCwfr6EyL7U/pKMExaCPmpWPn5+VkoIfpyUDI7+kLB+uorGvtT+ko4TFII+alY"
    "+fn5WSgh+nJQMjv6Qsn62vur+ko4TEoQ+alg+fn5WSAh+nJQMjv6Qsn60vur+lI4VCIw+alo+fn5YRAh+nJQKjv6StH6uvu7+lJA"
    "TBo4+amA+fn5aRj6ekg="
)

_CACHE_LOCK = threading.Lock()
_TERRAIN_CACHE: Optional[bytes] = None
_MINES_CACHE: Optional[dict[str, Any]] = None


def _to_i32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


def _imul32(a: int, b: int) -> int:
    return _to_i32(((a & 0xFFFFFFFF) * (b & 0xFFFFFFFF)) & 0xFFFFFFFF)


def hash_coords(x: int, y: int, salt: int = 0) -> int:
    """Tái lập chính xác hàm băm `Hn(t, n, e)` trong bundle JS."""
    h = (
        _imul32(int(x) + 271, 521288629)
        ^ _imul32(int(y) + 331, 1597334677)
        ^ _imul32(int(salt) + 1, 73244475)
    ) & 0xFFFFFFFF
    h = _imul32(h ^ (h >> 15), 739982445) & 0xFFFFFFFF
    return (h ^ (h >> 12)) & 0xFFFFFFFF


def node_id(x: int, y: int) -> int:
    """Mã hóa tọa độ `(x, y)` thành ID node (`uc`)."""
    return int(y) * _NODE_STRIDE + int(x)


def mine_bounds(x: int, y: int, tier: int) -> tuple[int, int, int]:
    """Trả về `(left, top, side)` của mỏ tài nguyên bậc `tier` (`je`)."""
    side = max(1, min(_MAX_MINE_TIER, int(tier)))
    half = (side - 1) // 2
    return int(x) - half, int(y) - half, side


def decode_terrain_rle(b64: str) -> bytes:
    """Giải mã RLE địa hình `$b` (mỗi byte: run = `1 + (r >> 3)`, value = `r & 7`)."""
    raw = base64.b64decode(b64)
    out = bytearray(_TERRAIN_SIZE)
    pos = 0
    for byte in raw:
        run = 1 + (byte >> 3)
        val = byte & 7
        end = pos + run
        if end > _TERRAIN_SIZE:
            raise ValueError(f"Invalid terrain RLE overflow: {end} > {_TERRAIN_SIZE}")
        out[pos:end] = bytes([val]) * run
        pos = end
    if pos != _TERRAIN_SIZE:
        raise ValueError(f"Invalid terrain size: {pos} != {_TERRAIN_SIZE}")
    return bytes(out)


def get_terrain_map() -> bytes:
    """Trả về mảng byte địa hình 512×512 (cache lười, an toàn đa luồng)."""
    global _TERRAIN_CACHE
    if _TERRAIN_CACHE is not None:
        return _TERRAIN_CACHE
    with _CACHE_LOCK:
        if _TERRAIN_CACHE is None:
            _TERRAIN_CACHE = decode_terrain_rle(TERRAIN_RLE_B64)
        return _TERRAIN_CACHE


def terrain_at(x: int, y: int) -> int:
    """Đọc mã địa hình tại `(x, y)` (`0..3` đất, `4` sông). Ngoài bản đồ trả `-1`."""
    ix = int(x)
    iy = int(y)
    if ix < 0 or iy < 0 or ix >= WORLD_MAP_SIZE or iy >= WORLD_MAP_SIZE:
        return -1
    return get_terrain_map()[iy * WORLD_MAP_SIZE + ix]


def _generate_sector_land_mines(sx: int, sy: int, terrain: bytes) -> list[dict[str, Any]]:
    """Tái lập `N6(sx, sy, Je)` sinh các mỏ trên cạn trong một sector 32×32."""
    mines: list[dict[str, Any]] = []
    occupied: set[int] = set()
    for r, mtype in enumerate(_LAND_MINE_TYPES):
        best: Optional[tuple[int, int, int, int]] = None  # (score, nid, x, y)
        for c in range(32):
            lx = sx * _SECTOR_SIZE + 2 + (hash_coords(sx, sy, 20 + r * 64 + c * 2) % 28)
            ly = sy * _SECTOR_SIZE + 2 + (hash_coords(sx, sy, 21 + r * 64 + c * 2) % 28)
            nid = node_id(lx, ly)
            terr = terrain[ly * WORLD_MAP_SIZE + lx]
            if terr == 4 or nid in occupied:
                continue
            matched = (terr == 0) if r == 0 else (terr == 1 if r == 1 else terr >= 2)
            score = 1 if matched else 0
            if best is None or score > best[0]:
                best = (score, nid, lx, ly)
            if score:
                break
        if best is not None:
            _, nid, lx, ly = best
            mines.append({"id": nid, "x": lx, "y": ly, "type": mtype, "water": False})
            occupied.add(nid)

    for mine in mines:
        tier = 1 + (hash_coords(mine["x"], mine["y"], 61) % _MAX_MINE_TIER)
        while tier > 1:
            left, top, side = mine_bounds(mine["x"], mine["y"], tier)
            blocked = False
            for py in range(top, top + side):
                if py < 0 or py >= WORLD_MAP_SIZE:
                    blocked = True
                    break
                row_off = py * WORLD_MAP_SIZE
                for px in range(left, left + side):
                    if px < 0 or px >= WORLD_MAP_SIZE:
                        blocked = True
                        break
                    if terrain[row_off + px] == 4 or (node_id(px, py) != mine["id"] and node_id(px, py) in occupied):
                        blocked = True
                        break
                if blocked:
                    break
            if not blocked:
                break
            tier -= 1
        mine["tier"] = tier
        mine["key"] = MINE_RESOURCE_TYPES[mine["type"]]
        left, top, side = mine_bounds(mine["x"], mine["y"], tier)
        for py in range(top, top + side):
            for px in range(left, left + side):
                occupied.add(node_id(px, py))
    return mines


def _generate_water_mines(land_mines: list[dict[str, Any]], terrain: bytes) -> list[list[dict[str, Any]]]:
    """Tái lập `Bp(e, Je)` và phần tạo mỏ nước (`index != 4`) trong `xb(Je)`."""
    occ = bytearray(_TERRAIN_SIZE)
    for mine in land_mines:
        left, top, side = mine_bounds(mine["x"], mine["y"], mine["tier"])
        for py in range(top, top + side):
            row_off = py * WORLD_MAP_SIZE
            for px in range(left, left + side):
                occ[row_off + px] = 1

    water_by_sector: list[list[dict[str, Any]]] = [[] for _ in range(_SECTORS_PER_AXIS * _SECTORS_PER_AXIS)]
    for ay in range(0, WORLD_MAP_SIZE, _WATER_GRID_STEP):
        for rx in range(0, WORLD_MAP_SIZE, _WATER_GRID_STEP):
            o = hash_coords(rx, ay, 267)
            s = 1 + (1 if (o % 5) >= 2 else 0) + (1 if (o % 5) == 4 else 0)
            for c in range(9):
                side = max(1, s - (c // 4))
                span = _WATER_GRID_STEP - side + 1
                dx = rx + (hash_coords(rx, ay, 493 + c * 2) % span)
                dy = ay + (hash_coords(rx, ay, 494 + c * 2) % span)
                if dx + side > WORLD_MAP_SIZE or dy + side > WORLD_MAP_SIZE:
                    continue
                is_river = terrain[dy * WORLD_MAP_SIZE + dx] == 4
                ok = True
                for py in range(dy, dy + side):
                    row_off = py * WORLD_MAP_SIZE
                    for px in range(dx, dx + side):
                        v = terrain[row_off + px]
                        if occ[row_off + px] or (v != 4 if is_river else v >= 3):
                            ok = False
                            break
                    if not ok:
                        break
                if not ok:
                    continue
                if is_river:
                    index = 4
                elif side == 1:
                    index = (o >> 5) % 2
                elif side == 3:
                    index = 2
                else:
                    index = 1 + ((o >> 5) % 2)
                if index != 4:
                    half = (side - 1) // 2
                    cx = dx + half
                    cy = dy + half
                    sec_idx = (cy // _SECTOR_SIZE) * _SECTORS_PER_AXIS + (cx // _SECTOR_SIZE)
                    water_by_sector[sec_idx].append(
                        {
                            "id": node_id(cx, cy),
                            "x": cx,
                            "y": cy,
                            "type": 0,
                            "tier": side,
                            "water": True,
                            "key": "grain",
                        }
                    )
                break
    return water_by_sector


def get_world_mines() -> dict[str, Any]:
    """Trả về toàn bộ mỏ đất và mỏ nước theo 16×16 sector (cache lười)."""
    global _MINES_CACHE
    if _MINES_CACHE is not None:
        return _MINES_CACHE
    with _CACHE_LOCK:
        if _MINES_CACHE is None:
            terrain = get_terrain_map()
            land_by_sector = [
                _generate_sector_land_mines(idx % _SECTORS_PER_AXIS, idx // _SECTORS_PER_AXIS, terrain)
                for idx in range(_SECTORS_PER_AXIS * _SECTORS_PER_AXIS)
            ]
            flat_land = [m for sec in land_by_sector for m in sec]
            water_by_sector = _generate_water_mines(flat_land, terrain)
            _MINES_CACHE = {"land": land_by_sector, "water": water_by_sector}
        return _MINES_CACHE


def find_nearby_mines(
    cx: int,
    cy: int,
    resource_key: str,
    *,
    sector_radius: int = 1,
    exclude_node_ids: Optional[set[int]] = None,
) -> list[dict[str, Any]]:
    """Tìm mỏ gần `(cx, cy)` khớp `resource_key` (`grain`/`wood`/`stone`/`iron`).

    Sắp xếp theo khoảng cách Euclid tăng dần; tự mở rộng thêm 1 vòng sector nếu vòng đầu rỗng.
    """
    key = str(resource_key or "").strip()
    if key not in MINE_RESOURCE_TYPES:
        return []
    excluded = exclude_node_ids or set()
    mines = get_world_mines()
    land_secs = mines["land"]
    water_secs = mines["water"]
    scx = max(0, min(_SECTORS_PER_AXIS - 1, int(cx) // _SECTOR_SIZE))
    scy = max(0, min(_SECTORS_PER_AXIS - 1, int(cy) // _SECTOR_SIZE))

    for rad in (max(0, int(sector_radius)), max(0, int(sector_radius)) + 1):
        results: list[dict[str, Any]] = []
        x0 = max(0, scx - rad)
        x1 = min(_SECTORS_PER_AXIS - 1, scx + rad)
        y0 = max(0, scy - rad)
        y1 = min(_SECTORS_PER_AXIS - 1, scy + rad)
        for sy in range(y0, y1 + 1):
            for sx in range(x0, x1 + 1):
                sidx = sy * _SECTORS_PER_AXIS + sx
                for m in land_secs[sidx]:
                    if m["key"] == key and m["id"] not in excluded:
                        dist = math.hypot(m["x"] - cx, m["y"] - cy)
                        results.append({**m, "distance": dist})
                if key == "grain":
                    for m in water_secs[sidx]:
                        if m["id"] not in excluded:
                            dist = math.hypot(m["x"] - cx, m["y"] - cy)
                            results.append({**m, "distance": dist})
        if results:
            results.sort(key=lambda item: (item["distance"], item["id"]))
            return results
    return []


def count_expand_3x3_room(origin_x: int, origin_y: int) -> int:
    """Đếm số ô đất hợp lệ (không sông, trong biên) quanh vùng 2×2 `(origin_x, origin_y)` cho mở 3×3."""
    ox = int(origin_x)
    oy = int(origin_y)
    # 4 hướng ứng viên 3×3 bao trùm vùng 2×2 [ox..ox+1, oy..oy+1]
    best = 0
    for dx, dy in ((0, 0), (-1, 0), (0, -1), (-1, -1)):
        x0 = ox + dx
        y0 = oy + dy
        valid = 0
        for py in range(y0, y0 + 3):
            for px in range(x0, x0 + 3):
                t = terrain_at(px, py)
                if 0 <= t < 4:
                    valid += 1
        if valid > best:
            best = valid
    # Cộng thêm số ô đất liền kề mở rộng ngoài biên 2×2 để phá hòa giữa các hướng cùng đạt 9/9
    ring_land = 0
    for py in range(oy - 1, oy + 3):
        for px in range(ox - 1, ox + 3):
            if ox <= px <= ox + 1 and oy <= py <= oy + 1:
                continue
            t = terrain_at(px, py)
            if 0 <= t < 4:
                ring_land += 1
    return best * 100 + ring_land
