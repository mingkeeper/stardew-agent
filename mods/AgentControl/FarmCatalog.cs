using Microsoft.Xna.Framework;

namespace AgentControl;

/// <summary>1.6.15 Data/Objects, classified by qualified ID, independent of locale, quality and live context tags.</summary>
internal static class FarmCatalog
{
    internal sealed record Group(string name, Color color);
    internal static readonly Dictionary<string, Group> Groups = new()
    {
        ["materials"] = new("基础材料", new Color(153, 102, 51)),
        ["minerals"] = new("矿产资源", new Color(120, 120, 120)),
        ["supplies"] = new("农业用品", new Color(72, 180, 70)),
        ["produce"] = new("农产品", new Color(255, 210, 50)),
        ["fishery"] = new("渔业", new Color(50, 150, 240)),
        ["food"] = new("加工与食品", new Color(245, 120, 40)),
        ["equipment"] = new("工具与设备", new Color(170, 85, 220)),
        ["other"] = new("其他", new Color(235, 235, 235)),
    };

    internal static readonly Dictionary<string, string> Objects = Load();

    private static Dictionary<string, string> Load()
    {
        var byId = new Dictionary<string, string>(StringComparer.Ordinal);
        void Add(string group, params string[] rows)
        {
            foreach (string id in rows.SelectMany(row => row.Split(' ')))
                byId.Add("(O)" + id, group);
        }

        Add("materials",
            "30 92 330 388 390 684 709 724 725 726 766 767 768 769 771 787 Moss MysticSyrup");
        Add("minerals",
            "60 62 64 66 68 70 72 74 80 82 84 86 334 335 336 337 338 378 380 382 384 386 535 536 537 538 539",
            "540 541 542 543 544 545 546 547 548 549 550 551 552 553 554 555 556 557 558 559 560 561 562 563",
            "564 565 566 567 568 569 570 571 572 573 574 575 576 577 578 749 848 852 881 896 909 910");
        Add("supplies",
            "69 178 251 273 292 297 299 301 302 309 310 311 347 368 369 370 371 413 425 427 429 431 433 437 439",
            "453 455 465 466 472 473 474 475 476 477 478 479 480 481 482 483 484 485 486 487 488 489 490 491",
            "492 493 494 495 496 497 498 499 628 629 630 631 632 633 680 745 770 802 805 831 833 835 857 872",
            "885 890 891 913 915 918 919 920 MixedFlowerSeeds MossySeed MysticTreeSeed CarrotSeeds",
            "SummerSquashSeeds BroccoliSeeds PowdermelonSeeds GoldenAnimalCracker BlueGrassStarter");
        Add("produce",
            "16 18 20 22 24 78 88 90 91 107 174 176 180 182 184 186 188 190 192 248 250 252 254 256 257 258 259",
            "260 262 264 266 268 270 271 272 274 276 278 280 281 282 283 284 289 296 300 304 305 376 396 398",
            "399 400 402 404 406 408 410 412 414 416 417 418 420 421 422 430 436 438 440 442 444 446 454 591",
            "593 595 597 613 634 635 636 637 638 803 815 829 830 832 834 851 889 928 Carrot SummerSquash",
            "Broccoli Powdermelon");
        Add("fishery",
            "128 129 130 131 132 136 137 138 139 140 141 142 143 144 145 146 147 148 149 150 151 152 153 154",
            "155 156 157 158 159 160 161 162 163 164 165 267 269 372 392 393 394 397 682 685 686 687 691 692",
            "693 694 695 698 699 700 701 702 703 704 705 706 707 708 710 715 716 717 718 719 720 721 722 723",
            "734 774 775 795 796 797 798 799 800 812 814 836 837 838 856 877 898 899 900 901 902 908",
            "GoldenBobber DeluxeBait SonarBobber SpecificBait ChallengeBait SeaJelly CaveJelly RiverJelly Goby");
        Add("food",
            "167 194 195 196 197 198 199 200 201 202 203 204 205 206 207 208 209 210 211 212 213 214 215 216",
            "218 219 220 221 222 223 224 225 226 227 228 229 230 231 232 233 234 235 236 237 238 239 240 241",
            "242 243 244 245 246 247 253 265 279 303 306 307 308 340 342 344 346 348 349 350 351 395 403 419",
            "423 424 426 428 432 445 447 456 457 459 604 605 606 607 608 609 610 611 612 614 618 648 649 651",
            "727 728 729 730 731 732 733 772 773 807 873 874 903 904 905 906 907 917 921 Raisins DriedFruit",
            "DriedMushrooms StardropTea SmokedFish MossSoup");
        Add("equipment",
            "93 94 286 287 288 293 298 322 323 324 325 326 328 329 331 333 341 401 405 407 409 411 415 441 516",
            "517 518 519 520 521 522 523 524 525 526 527 528 529 530 531 532 533 534 599 621 645 746 801 810",
            "811 839 840 841 859 860 861 862 863 880 887 888 893 894 895 911 926 927 929 TentKit");
        Add("other",
            "0 2 4 6 8 10 12 14 25 32 34 36 38 40 42 44 46 48 50 52 54 56 58 71 73 75 76 77 79 95 96 97 98 99",
            "100 101 102 103 104 105 106 108 109 110 111 112 113 114 115 116 117 118 119 120 121 122 123 124",
            "125 126 127 166 168 169 170 171 172 191 261 275 277 290 294 295 313 314 315 316 317 318 319 320",
            "321 343 373 434 449 450 452 458 460 461 463 464 579 580 581 582 583 584 585 586 587 588 589 590",
            "668 670 674 675 676 677 678 679 681 688 689 690 742 747 748 750 751 760 762 764 765 784 785 786",
            "788 789 790 791 792 793 794 808 809 816 817 818 819 820 821 822 823 824 825 826 827 828 842 843",
            "844 845 846 847 849 850 858 864 865 866 867 868 869 870 875 876 879 882 883 884 886 892 897 922",
            "923 924 925 930 FarAwayStone CalicoEgg CalicoEggStone_0 CalicoEggStone_1 CalicoEggStone_2",
            "MysteryBox TroutDerbyTag GreenRainWeeds0 GreenRainWeeds1 GreenRainWeeds2 GreenRainWeeds3",
            "GreenRainWeeds4 GreenRainWeeds5 GreenRainWeeds6 GreenRainWeeds7 VolcanoGoldNode PrizeTicket",
            "GoldCoin TreasureTotem SeedSpot PurpleBook SkillBook_0 SkillBook_2 SkillBook_1 SkillBook_3",
            "SkillBook_4 Book_Trash Book_Crabbing Book_Bombs Book_Roe Book_WildSeeds Book_Woodcutting",
            "Book_Defense Book_Friendship Book_Void Book_Speed Book_Marlon Book_PriceCatalogue",
            "Book_QueenOfSauce Book_Diamonds Book_Mystery Book_AnimalCatalogue Book_Speed2 GoldenMysteryBox",
            "VolcanoCoalNode0 VolcanoCoalNode1 PotOfGold Book_Artifact Book_Horse ButterflyPowder PetLicense",
            "Book_Grass BasicCoalNode0 BasicCoalNode1");
        return byId;
    }

    internal static string Category(string id)
        => Objects.TryGetValue(id, out string? group) ? group : id.Split(')')[0] switch
        {
            "(BC" or "(T" or "(W" or "(H" or "(S" or "(P" or "(B" or "(F" or "(TR" or "(FL" or "(WP" => "equipment",
            _ => "other",
        };
}
