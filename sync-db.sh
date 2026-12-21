rsync -avz --ignore-existing ssaw:~/db_backups/complete_evenings/ db_backups/
rsync -avz --ignore-existing --exclude complete_evenings ssaw:~/db_backups/ db_backups/
rsync -avz --ignore-existing ssaw:~/media/ media/
